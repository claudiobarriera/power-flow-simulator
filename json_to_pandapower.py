"""Electrical Flow v4 JSON -> pandapower.

Usage in Jupyter:
    from json_to_pandapower_v2 import load_network, run_power_flow
    net, mapping = load_network('electrical-flow.json')
    run_power_flow(net)

Only the five currently supported editor components are handled. Wires are
ideal conductors; the breaker is a bus-bus switch; the 'motor' icon is a load.
"""
import json
import math
from collections import defaultdict
from pathlib import Path

PORTS = {
    'generator': {'terminal'},
    'breaker': {'terminal_1', 'terminal_2'},
    'busbar': {'bus'},
    'transformer': {'hv', 'lv'},
    'motor': {'terminal'},
}


def _params(data, keys):
    """Pass defined optional inputs; JSON null / empty strings mean unspecified."""
    return {k: data[k] for k in keys if k in data and data[k] is not None
            and data[k] != ''}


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
        if n['data'].get('pp_extra'):
            raise ValueError(f"{n['data'].get('name')}: pp_extra not yet supported by translator")

    # Union-find: each electrically connected set of ideal wire terminals is
    # one pandapower bus. Breaker and transformer terminals remain distinct.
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
    for terminals in groups.values():
        volts = []
        busbars = []
        for nid, port in terminals:
            node = by_id[nid]
            kind, d = node['kind'], node['data']
            voltage = (d.get(port) if kind == 'transformer'
                       else d.get('voltage'))
            if voltage is not None:
                volts.append(float(voltage))
            if kind == 'busbar':
                busbars.append(node)
        if not volts:
            raise ValueError(f'No nominal voltage for terminals {terminals}')
        if min(volts) <= 0 or max(volts) - min(volts) > 1e-6:
            raise ValueError(f'Conflicting/invalid nominal voltages: {terminals}: {volts}')
        if len(busbars) > 1:
            raise ValueError('Multiple busbars connected by ideal wires are not supported yet')
        data = busbars[0]['data'] if busbars else {}
        name = data.get('name') or 'Junction: ' + ', '.join(nid + '.' + port for nid, port in terminals)
        kwargs = _params(data, ['min_vm_pu', 'max_vm_pu', 'zone', 'in_service'])
        index = pp.create_bus(net, vn_kv=volts[0], name=name, **kwargs)
        for nid, port in terminals:
            bus_of[(nid, port)] = index
            mapping['terminals'][f'{nid}.{port}'] = index

    def remember(n, element, index):
        mapping['nodes'][n['id']] = {'element': element, 'index': int(index),
                                    'name': n['data']['name']}

    for n in nodes:
        kind, d, nid = n['kind'], n['data'], n['id']
        if kind == 'busbar':
            remember(n, 'bus', bus_of[(nid, 'bus')])
        elif kind == 'generator':
            opts = _params(d, ['vm_pu', 'sn_mva', 'slack', 'slack_weight', 'scaling',
                               'in_service', 'min_p_mw', 'max_p_mw', 'min_q_mvar',
                               'max_q_mvar', 'controllable', 'xdss_pu', 'rdss_ohm',
                               'cos_phi'])
            # Editor uses 'rating' and 'voltage'; pandapower uses 'sn_mva' and 'vn_kv'.
            if d.get('rating') is not None:
                opts['sn_mva'] = d['rating']
            if d.get('voltage') is not None:
                opts['vn_kv'] = d['voltage']
            idx = pp.create_gen(net, bus=bus_of[(nid, 'terminal')],
                                p_mw=d['power'], name=d['name'], **opts)
            remember(n, 'gen', idx)
        elif kind == 'breaker':
            a, b = bus_of[(nid, 'terminal_1')], bus_of[(nid, 'terminal_2')]
            if a == b:
                raise ValueError(f"{d['name']}: both breaker terminals on the same bus")
            if abs(net.bus.at[a, 'vn_kv'] - net.bus.at[b, 'vn_kv']) > 1e-6:
                raise ValueError(f"{d['name']}: breaker connects different nominal voltages")
            # A switch has 'closed' but no independent in_service flag in pandapower.
            closed = bool(d.get('closed', True) and d.get('in_service', True))
            opts = _params(d, ['type', 'z_ohm'])
            idx = pp.create_switch(net, bus=a, element=b, et='b', closed=closed,
                                   name=d['name'], **opts)
            remember(n, 'switch', idx)
        elif kind == 'transformer':
            required = ['rating', 'hv', 'lv', 'vk_percent', 'vkr_percent', 'pfe_kw', 'i0_percent']
            missing = [key for key in required if d.get(key) is None]
            if missing:
                raise ValueError(f"{d['name']}: missing transformer parameters {missing}")
            opts = _params(d, ['shift_degree', 'parallel', 'df', 'in_service',
                               'max_loading_percent', 'vector_group', 'tap_side',
                               'tap_neutral', 'tap_min', 'tap_max', 'tap_pos',
                               'tap_step_percent', 'tap_step_degree', 'vk0_percent',
                               'vkr0_percent', 'mag0_percent', 'mag0_rx',
                               'si0_hv_partial'])
            idx = pp.create_transformer_from_parameters(
                net, hv_bus=bus_of[(nid, 'hv')], lv_bus=bus_of[(nid, 'lv')],
                sn_mva=d['rating'], vn_hv_kv=d['hv'], vn_lv_kv=d['lv'],
                vk_percent=d['vk_percent'], vkr_percent=d['vkr_percent'],
                pfe_kw=d['pfe_kw'], i0_percent=d['i0_percent'], name=d['name'], **opts)
            remember(n, 'trafo', idx)
        elif kind == 'motor':
            opts = _params(d, ['q_mvar', 'scaling', 'in_service', 'const_z_percent',
                               'const_i_percent', 'controllable', 'min_p_mw',
                               'max_p_mw', 'min_q_mvar', 'max_q_mvar'])
            idx = pp.create_load(net, bus=bus_of[(nid, 'terminal')],
                                 p_mw=d['power'], name=d['name'], **opts)
            remember(n, 'load', idx)

    active_slacks = net.gen[net.gen.slack.astype(bool) & net.gen.in_service.astype(bool)]
    if active_slacks.empty:
        raise ValueError('At least one in-service generator must be set as slack')
    return net, mapping


def load_network(path):
    with open(Path(path), encoding='utf-8') as f:
        return build_network(json.load(f))


def run_power_flow(net):
    import pandapower as pp
    pp.runpp(net)
    for title, name in [('Bus', 'res_bus'), ('Generator', 'res_gen'),
                        ('Switch', 'switch'), ('Transformer', 'res_trafo'),
                        ('Load', 'res_load')]:
        table = getattr(net, name)
        if not table.empty:
            print(f'\n{title}\n{table.to_string()}')
    return net


if __name__ == '__main__':
    import sys
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python json_to_pandapower_v2.py electrical-flow.json')
    network, id_mapping = load_network(sys.argv[1])
    run_power_flow(network)
