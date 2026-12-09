import sys, array, ctypes
sys.path.insert(0, "/home/gyr/feedback/uid77113/q25_padmask")
import cases, core
try:
    import numpy as np
    HAVE_NP = True
except Exception:
    HAVE_NP = False

blob = cases.blob("wide", 33)
exp = cases.base_run(blob)

# 1) list out
o = [0.0]*8
core.run(blob, o)
assert all(float(o[i]) == float(exp[i]) for i in range(8)), ("list", o, exp)
print("list out OK")

# 2) numpy float64 out
if HAVE_NP:
    o = np.zeros(8, dtype=np.float64)
    core.run(blob, o)
    assert all(float(o[i]) == float(exp[i]) for i in range(8)), ("np", o, exp)
    print("numpy out OK", o[:3])

# 3) bytearray blob
bb = bytearray(blob)
o = array.array("d",[0.0])*8
core.run(bb, o)
assert all(float(o[i]) == float(exp[i]) for i in range(8)), "bytearray blob"
print("bytearray blob OK")

# 4) memoryview blob
mv = memoryview(blob)
o = array.array("d",[0.0])*8
core.run(mv, o)
assert all(float(o[i]) == float(exp[i]) for i in range(8)), "memoryview blob"
print("memoryview blob OK")

# 5) ctypes double array out
o = (ctypes.c_double*8)()
core.run(blob, o)
assert all(float(o[i]) == float(exp[i]) for i in range(8)), "ctypes out"
print("ctypes array out OK")

# 6) empty-all-rows descriptor (K=1,B=3, all lens 0, L=4)
b = cases.make([[[],[],[]]], ver=3, scale=2.5, width=4)
o = array.array("d",[0.0])*8
core.run(b, o)
e = cases.base_run(b)
assert all(float(o[i])==float(e[i]) for i in range(8)), (o,e)
assert float(o[0])==0 and float(o[1])==12 and float(o[2])==0 and float(o[5])==0 and float(o[7])==0
print("all-empty rows OK", list(o))

# 7) single value, negative scale, signed zeros
b = cases.make([[[-0.0, 0.0, -0.0]]], ver=1, scale=-2.0)
o = array.array("d",[0.0])*8
core.run(b, o)
e = cases.base_run(b)
assert all(float(o[i])==float(e[i]) for i in range(8)), (o,e)
import math
assert o[3] == e[3] and math.copysign(1.0, o[3]) == 1.0  # -0.0 / -2.0 = +0.0
print("signed-zero/neg-scale OK", list(o), "min sign", math.copysign(1.0, o[3]))
print("ALT TYPES ALL OK")
