"""Electrical Flow JSON -> pandapower (v3/v4 compatible, including Line and External Grid).

Usage:
    from json_to_pandapower import load_network, run_power_flow
    net, mapping = load_network('electrical-flow.json')
    run_power_flow(net)

Ideal wires merge terminals into electrical buses. Lines, transformers and
breakers retain separate electrical terminals. Extra pandapower keyword inputs
can be supplied through each node's pp_extra object.
"""
import json
from collections import defaultdict
from pathlib import Path

PORTS = {
    'generator': {'terminal'},
    'ext_grid': {'terminal'},
    'breaker': {'terminal_1', 'terminal_2'},
    'busbar': {'bus'},
    'line': {'from', 'to'},
    'transformer': {'hv', 'lv'},
    'motor': {'terminal'},
}

LINE_OPTIONAL = [
    'type', 'in_service', 'df', 'parallel', 'g_us_per_km',
    'max_loading_percent', 'alpha', 'temperature_degree_celsius',
    'r0_ohm_per_km', 'x0_ohm_per_km', 'c0_nf_per_km', 'g0_us_per_km',
    'endtemp_degree', 'tdpf', 'wind_speed_m_per_s', 'wind_angle_degree',
    'conductor_outer_diameter_m', 'air_temperature_degree_celsius',
    'reference_temperature_degree_celsius', 'solar_radiation_w_per_sq_m',
    'solar_absorptivity', 'emissivity', 'r_theta_kelvin_per_mw',
    'mc_joule_per_m_k',
]
EXT_GRID_OPTIONAL = [
    'vm_pu', 'va_degree', 'in_service', 'slack_weight', 'controllable',
    's_sc_max_mva', 's_sc_min_mva', 'rx_max', 'rx_min',
    'r0x0_max', 'x0x_max', 'max_p_mw', 'min_p_mw',
    'max_q_mvar', 'min_q_mvar',
]


def _params(data, keys):
    """Omit optional null/empty inputs, preserving false and zero."""
    return {key: data[key] for key in keys
            if key in data and data[key] is not None and data[key] != ''}


def _extras(data, reserved):
    extra = data.get('pp_extra') or {}
    if not isinstance(extra, dict):
        raise ValueError('pp_extra must be a JSON object')
    forbidden = set(extra) & set(reserved)
    if forbidden:
        raise ValueError(f'pp_extra cannot override: {sorted(forbidden)}')
    return {k: v for k, v in extra.items() if v is not None and v != ''}


def _required(data, fields, name):
    missing = [k for k in fields if data.get(k) is None or data.get(k) == '']
    if missing:
        raise ValueError(f'{name}: missing parameters {missing}')


def build_network(doc):
    import pandapower as pp

    if doc.get('format') != 'electrical-flow-demo' or doc.get('version') not in (3, 4):
        raise ValueError('Expected Electrical Flow JSON format, version 3 or 4')
    nodes = doc['nodes']
    by_id = {n['id']: n for n in nodes}
    if len(by_id) != len(nodes):
        raise ValueError('Duplicate node IDs')
    for n in nodes:
        if n['kind'] not in PORTS:
            raise ValueError(f"Unsupported component: {n['kind']}")

    parent = {}

    def find(x):
        parent.setdefault(x, x)
        if parent[x] != x:
            parent[x] = find(parent[x])
        return parent[x]

    def join(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for n in nodes:
        for port in PORTS[n['kind']]:
            find((n['id'], port))
    for edge in doc['edges']:
        a, b = by_id.get(edge['a']), by_id.get(edge['b'])
        if a is None or b is None:
            raise ValueError(f"Edge {edge['id']} refers to an unknown component")
        if edge['ap'] not in PORTS[a['kind']] or edge['bp'] not in PORTS[b['kind']]:
            raise ValueError(f"Edge {edge['id']} has an unknown terminal")
        join((edge['a'], edge['ap']), (edge['b'], edge['bp']))

    groups = defaultdict(list)
    for terminal in parent:
        groups[find(terminal)].append(terminal)

    net = pp.create_empty_network()
    bus_of = {}
    mapping = {'nodes': {}, 'terminals': {}}

    # Nominal voltage is a property of the electrical bus. For a line or
    # external grid it must come from an attached busbar/voltage-bearing node.
    for terminals in groups.values():
        volts, busbars = [], []
        for nid, port in terminals:
            node = by_id[nid]
            kind, data = node['kind'], node['data']
            if kind == 'transformer':
                voltage = data.get(port)
            elif kind in ('line', 'ext_grid', 'breaker'):
                voltage = None
            else:
                voltage = data.get('voltage')
            if voltage is not None:
                volts.append(float(voltage))
            if kind == 'busbar':
                busbars.append(node)
        if not volts:
            raise ValueError(f'No nominal voltage for terminals {terminals}. Connect a busbar with voltage.')
        if min(volts) <= 0 or max(volts) - min(volts) > 1e-6:
            raise ValueError(f'Conflicting/invalid nominal voltages: {terminals}: {volts}')
        if len(busbars) > 1:
            raise ValueError('Multiple busbars connected by ideal wires are not supported yet')
        data = busbars[0]['data'] if busbars else {}
        name = data.get('name') or 'Junction: ' + ', '.join(nid + '.' + port for nid, port in terminals)
        opts = _params(data, ['min_vm_pu', 'max_vm_pu', 'zone', 'in_service'])
        opts.update(_extras(data, ['vn_kv', 'name', *opts]))
        index = pp.create_bus(net, vn_kv=volts[0], name=name, **opts)
        for nid, port in terminals:
            bus_of[(nid, port)] = index
            mapping['terminals'][f'{nid}.{port}'] = index

    def remember(node, element, index):
        mapping['nodes'][node['id']] = {
            'element': element, 'index': int(index), 'name': node['data']['name']
        }

    for n in nodes:
        kind, d, nid = n['kind'], n['data'], n['id']
        name = d['name']
        if kind == 'busbar':
            remember(n, 'bus', bus_of[(nid, 'bus')])
        elif kind == 'generator':
            _required(d, ['power'], name)
            opts = _params(d, ['vm_pu', 'sn_mva', 'slack', 'slack_weight', 'scaling',
                               'in_service', 'min_p_mw', 'max_p_mw', 'min_q_mvar',
                               'max_q_mvar', 'controllable', 'xdss_pu', 'rdss_ohm', 'cos_phi'])
            if d.get('rating') is not None:
                opts['sn_mva'] = d['rating']
            if d.get('voltage') is not None:
                opts['vn_kv'] = d['voltage']
            opts.update(_extras(d, ['bus', 'p_mw', 'name', *opts]))
            idx = pp.create_gen(net, bus=bus_of[(nid, 'terminal')],
                                p_mw=d['power'], name=name, **opts)
            remember(n, 'gen', idx)
        elif kind == 'ext_grid':
            opts = _params(d, EXT_GRID_OPTIONAL)
            opts.update(_extras(d, ['bus', 'name', *opts]))
            idx = pp.create_ext_grid(net, bus=bus_of[(nid, 'terminal')], name=name, **opts)
            remember(n, 'ext_grid', idx)
        elif kind == 'breaker':
            a, b = bus_of[(nid, 'terminal_1')], bus_of[(nid, 'terminal_2')]
            if a == b:
                raise ValueError(f'{name}: both breaker terminals on the same bus')
            if abs(net.bus.at[a, 'vn_kv'] - net.bus.at[b, 'vn_kv']) > 1e-6:
                raise ValueError(f'{name}: breaker connects different nominal voltages')
            closed = bool(d.get('closed', True) and d.get('in_service', True))
            opts = _params(d, ['type', 'z_ohm'])
            opts.update(_extras(d, ['bus', 'element', 'et', 'closed', 'name', *opts]))
            idx = pp.create_switch(net, bus=a, element=b, et='b', closed=closed,
                                   name=name, **opts)
            remember(n, 'switch', idx)
        elif kind == 'line':
            required = ['length_km', 'r_ohm_per_km', 'x_ohm_per_km',
                        'c_nf_per_km', 'max_i_ka']
            _required(d, required, name)
            if float(d['length_km']) <= 0 or float(d['max_i_ka']) <= 0:
                raise ValueError(f'{name}: length_km and max_i_ka must be positive')
            a, b = bus_of[(nid, 'from')], bus_of[(nid, 'to')]
            if a == b:
                raise ValueError(f'{name}: line ends must connect to distinct buses')
            if abs(net.bus.at[a, 'vn_kv'] - net.bus.at[b, 'vn_kv']) > 1e-6:
                raise ValueError(f'{name}: line connects buses with different nominal voltages')
            opts = _params(d, LINE_OPTIONAL)
            opts.update(_extras(d, ['from_bus', 'to_bus', 'name', *required, *opts]))
            idx = pp.create_line_from_parameters(
                net, from_bus=a, to_bus=b, name=name,
                **{k: d[k] for k in required}, **opts)
            remember(n, 'line', idx)
        elif kind == 'transformer':
            required = ['rating', 'hv', 'lv', 'vk_percent', 'vkr_percent', 'pfe_kw', 'i0_percent']
            _required(d, required, name)
            opts = _params(d, ['shift_degree', 'parallel', 'df', 'in_service',
                               'max_loading_percent', 'vector_group', 'tap_side',
                               'tap_neutral', 'tap_min', 'tap_max', 'tap_pos',
                               'tap_step_percent', 'tap_step_degree', 'vk0_percent',
                               'vkr0_percent', 'mag0_percent', 'mag0_rx', 'si0_hv_partial'])
            opts.update(_extras(d, ['hv_bus', 'lv_bus', 'sn_mva', 'vn_hv_kv', 'vn_lv_kv',
                                    'vk_percent', 'vkr_percent', 'pfe_kw', 'i0_percent',
                                    'name', *opts]))
            idx = pp.create_transformer_from_parameters(
                net, hv_bus=bus_of[(nid, 'hv')], lv_bus=bus_of[(nid, 'lv')],
                sn_mva=d['rating'], vn_hv_kv=d['hv'], vn_lv_kv=d['lv'],
                vk_percent=d['vk_percent'], vkr_percent=d['vkr_percent'],
                pfe_kw=d['pfe_kw'], i0_percent=d['i0_percent'], name=name, **opts)
            remember(n, 'trafo', idx)
        elif kind == 'motor':
            _required(d, ['power'], name)
            opts = _params(d, ['q_mvar', 'scaling', 'in_service', 'const_z_percent',
                               'const_i_percent', 'controllable', 'min_p_mw',
                               'max_p_mw', 'min_q_mvar', 'max_q_mvar'])
            opts.update(_extras(d, ['bus', 'p_mw', 'name', *opts]))
            idx = pp.create_load(net, bus=bus_of[(nid, 'terminal')],
                                 p_mw=d['power'], name=name, **opts)
            remember(n, 'load', idx)

    has_ext_grid = not net.ext_grid.empty and bool(net.ext_grid.in_service.fillna(False).any())
    has_slack_gen = (not net.gen.empty and
                     bool((net.gen.slack.fillna(False).astype(bool) &
                           net.gen.in_service.fillna(False).astype(bool)).any()))
    if not (has_ext_grid or has_slack_gen):
        raise ValueError('At least one in-service External Grid or slack Generator is required')
    return net, mapping


def load_network(path):
    with open(Path(path), encoding='utf-8') as f:
        return build_network(json.load(f))


def run_power_flow(net):
    import pandapower as pp
    pp.runpp(net)
    for title, name in [('Bus', 'res_bus'), ('External Grid', 'res_ext_grid'),
                        ('Generator', 'res_gen'), ('Switch', 'switch'),
                        ('Line', 'res_line'), ('Transformer', 'res_trafo'),
                        ('Load', 'res_load')]:
        table = getattr(net, name)
        if not table.empty:
            print(f'\n{title}\n{table.to_string()}')
    return net


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python json_to_pandapower.py electrical-flow.json')
    network, id_mapping = load_network(sys.argv[1])
    run_power_flow(network)
