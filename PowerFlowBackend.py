"""Local Electrical Flow backend. Start: python PowerFlowBackend.py"""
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
            results[node_id] = {k: row[k] for k in row.index}
        elif kind == 'ext_grid':
            row = net.res_ext_grid.loc[idx]
            bus = int(net.ext_grid.loc[idx, 'bus'])
            results[node_id] = {**row.to_dict(),
                                'vm_pu': net.res_bus.loc[bus, 'vm_pu'],
                                'va_degree': net.res_bus.loc[bus, 'va_degree']}
        elif kind == 'bus':
            row = net.res_bus.loc[idx]
            results[node_id] = {**row.to_dict(), 'vn_kv': net.bus.loc[idx, 'vn_kv']}
        elif kind == 'line':
            results[node_id] = net.res_line.loc[idx].to_dict()
        elif kind == 'trafo':
            results[node_id] = net.res_trafo.loc[idx].to_dict()
        elif kind == 'load':
            row = net.res_load.loc[idx]
            bus = int(net.load.loc[idx, 'bus'])
            results[node_id] = {**row.to_dict(),
                                'vm_pu': net.res_bus.loc[bus, 'vm_pu'],
                                'vn_kv': net.bus.loc[bus, 'vn_kv']}
        elif kind == 'switch':
            results[node_id] = {'closed': bool(net.switch.loc[idx, 'closed'])}

    tables = {}
    for name in ('res_bus', 'res_gen', 'res_ext_grid', 'res_line',
                 'res_trafo', 'res_load'):
        table = getattr(net, name)
        tables[name] = table.reset_index().to_dict(orient='records')
    return clean({'converged': True, 'results': results,
                  'buses': tables['res_bus'], 'tables': tables})


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        # Only known static files in the project directory can be served.
        paths = {
            '/': ('PowerFlowDesign.html', 'text/html; charset=utf-8'),
            '/index.html': ('PowerFlowDesign.html', 'text/html; charset=utf-8'),
            '/PowerFlowDesign.html': ('PowerFlowDesign.html', 'text/html; charset=utf-8'),
            '/PowerFlowDesign.css': ('PowerFlowDesign.css', 'text/css; charset=utf-8'),
            '/PowerFlowDesign.js': ('PowerFlowDesign.js', 'text/javascript; charset=utf-8'),
        }
        if self.path not in paths:
            self.send_error(404)
            return
        filename, content_type = paths[self.path]
        path = HERE / filename
        if not path.is_file():
            self.send_error(404, f'Missing file: {filename}')
            return
        content = path.read_bytes()
        self.send_response(200)
        self.send_header('Content-Type', content_type)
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
        payload = json.dumps(response, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


if __name__ == '__main__':
    print('Apri http://127.0.0.1:8765 nel browser')
    ThreadingHTTPServer(('127.0.0.1', 8765), Handler).serve_forever()
