"""Local Electrical Flow backend. Start: python PowerFlowBackend.py"""
import json
import math
from pathlib import Path
from pprint import pformat
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from json_to_pandapower import build_network

PAGE = Path(__file__).resolve().parent / 'PowerFlowDesign.html'

# Debug script returned with every request (also on errors): rebuilds the same net.
SCRIPT = '''"""Rebuild the pandapower network sent by the web editor and run the power flow.
Keep this file next to json_to_pandapower.py.
mapping['nodes'] links each editor node id to its pandapower element and index."""
import pandapower as pp
from json_to_pandapower import build_network

DOC = __DOC__

net, mapping = build_network(DOC)
print(mapping['nodes'])
# pp.to_json(net, 'network.json')   # uncomment to save the pandapower net
pp.runpp(net)
print(net.res_bus)
'''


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
            results[node_id] = net.res_gen.loc[idx].to_dict()
        elif kind == 'ext_grid':
            bus = int(net.ext_grid.loc[idx, 'bus'])
            results[node_id] = {**net.res_ext_grid.loc[idx].to_dict(),
                                'vm_pu': net.res_bus.loc[bus, 'vm_pu'],
                                'va_degree': net.res_bus.loc[bus, 'va_degree']}
        elif kind == 'bus':
            results[node_id] = {**net.res_bus.loc[idx].to_dict(),
                                'vn_kv': net.bus.loc[idx, 'vn_kv']}
        elif kind == 'line':
            results[node_id] = net.res_line.loc[idx].to_dict()
        elif kind == 'trafo':
            results[node_id] = net.res_trafo.loc[idx].to_dict()
        elif kind == 'load':
            bus = int(net.load.loc[idx, 'bus'])
            results[node_id] = {**net.res_load.loc[idx].to_dict(),
                                'vm_pu': net.res_bus.loc[bus, 'vm_pu'],
                                'vn_kv': net.bus.loc[bus, 'vn_kv']}
        elif kind == 'switch':
            results[node_id] = {'closed': bool(net.switch.loc[idx, 'closed'])}
    return clean({'converged': True, 'results': results, 'mapping': mapping['nodes']})


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, content_type, payload):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        if self.path in ('/', '/index.html', '/PowerFlowDesign.html') and PAGE.is_file():
            self.reply(200, 'text/html; charset=utf-8', PAGE.read_bytes())
        else:
            self.send_error(404)

    def do_POST(self):
        if self.path != '/api/powerflow':
            self.send_error(404)
            return
        doc, status = None, 200
        try:
            size = int(self.headers.get('Content-Length', '0'))
            if size <= 0 or size > 2_000_000:
                raise ValueError('Invalid request size')
            doc = json.loads(self.rfile.read(size))
            if len(doc.get('nodes', [])) > 500 or len(doc.get('edges', [])) > 1000:
                raise ValueError('Network too large for prototype')
            response = solve(doc)
        except Exception as exc:
            response, status = {'error': str(exc)}, 422
        if isinstance(doc, dict):  # script available even when the calculation fails
            response['script'] = SCRIPT.replace('__DOC__', pformat(doc, width=110, sort_dicts=False))
        self.reply(status, 'application/json; charset=utf-8',
                   json.dumps(response, allow_nan=False).encode('utf-8'))


if __name__ == '__main__':
    print('Apri http://127.0.0.1:8765 nel browser')
    ThreadingHTTPServer(('127.0.0.1', 8765), Handler).serve_forever()
