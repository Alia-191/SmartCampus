# Converts campus_model.glb into campus_model.json (embedded glTF) that index.html loads.
# Usage: python tools/glb_to_json.py path/to/campus_model.glb
import json, struct, base64, sys
b = open(sys.argv[1], 'rb').read()
jl = struct.unpack('<I', b[12:16])[0]
j = json.loads(b[20:20+jl])
bl = struct.unpack('<I', b[20+jl:24+jl])[0]
binc = b[28+jl:28+jl+bl]
j['buffers'] = [{'byteLength': len(binc), 'uri': 'data:application/octet-stream;base64,' + base64.b64encode(binc).decode()}]
open('campus_model.json', 'w').write(json.dumps(j, separators=(',', ':')))
print('wrote campus_model.json')
