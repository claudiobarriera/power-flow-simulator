import json
import math
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from json_to_pandapower import build_network

HERE = Path(__file__).resolve().parent


def clean(value):
    if isinstance(value, dict):
        return {str(k): clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    try:
        value = value.item()
    except AttributeError:
        pass
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def solve(document):
    import pandapower as pp
    net, mapping = build_network(document)
    pp.runpp(net)
    if not net.converged:
        raise ValueError('Power Flow did not converge')
    results = {}
    for node_id, info in mapping['nodes'].items():
        kind, idx = info['element'], info['index']
        if kind == 'gen':
            row = net.res_gen.loc[idx]
            results[node_id] = {'p_mw': row.p_mw, 'q_mvar': row.q_mvar,
                                'vm_pu': row.vm_pu, 'va_degree': row.va_degree}
        elif kind == 'bus':
            row = net.res_bus.loc[idx]
            results[node_id] = {'vm_pu': row.vm_pu, 'va_degree': row.va_degree,
                                'vn_kv': net.bus.loc[idx, 'vn_kv']}
        elif kind == 'trafo':
            row = net.res_trafo.loc[idx]
            results[node_id] = {k: row[k] for k in ['p_hv_mw','q_hv_mvar','p_lv_mw',
                'q_lv_mvar','pl_mw','ql_mvar','vm_hv_pu','vm_lv_pu','loading_percent']}
        elif kind == 'load':
            row = net.res_load.loc[idx]
            bus = int(net.load.loc[idx, 'bus'])
            results[node_id] = {'p_mw': row.p_mw, 'q_mvar': row.q_mvar,
                                'vm_pu': net.res_bus.loc[bus, 'vm_pu'],
                                'vn_kv': net.bus.loc[bus, 'vn_kv']}
        elif kind == 'switch':
            results[node_id] = {'closed': bool(net.switch.loc[idx, 'closed'])}
    return clean({'converged': True, 'results': results,
                  'buses': clean(net.res_bus.reset_index().to_dict(orient='records'))})


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path not in ('/', '/index.html'):
            self.send_error(404)
            return
        path = HERE / 'PowerFlowDesign.html'
        if not path.is_file():
            self.send_error(404, 'Run create_PowerFlowDesign.py first')
            return
        content = path.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_POST(self):
        if self.path != '/api/powerflow':
            self.send_error(404)
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if size <= 0 or size > 2_000_000:
                raise ValueError('Invalid request size')
            data = json.loads(self.rfile.read(size))
            if len(data.get('nodes', [])) > 500 or len(data.get('edges', [])) > 1000:
                raise ValueError('Network too large for prototype')
            response = solve(data)
            status = 200
        except Exception as exc:
            response = {'error': str(exc)}
            status = 422
        payload = json.dumps(response, allow_nan=False).encode()
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == '__main__':
    print('Apri http://127.0.0.1:8765 nel browser')
    ThreadingHTTPServer(('127.0.0.1', 8765), Handler).serve_forever()
