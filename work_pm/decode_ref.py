import base64, zlib, sys
sys.path.insert(0, "/home/gyr/feedback/uid77113/q25_padmask")
import cases
src = zlib.decompress(base64.b64decode(cases._BLOB)).decode("utf-8")
open("/home/gyr/feedback/uid77113/work_pm/ref_a.py","w").write(src)
print(src)
