import sys, array, math
sys.path.insert(0, "/home/gyr/feedback/uid77113/q25_padmask")
import cases, core
print("native loaded:", core.core._PM_RUN is not None)

def out(): return array.array("d", [0.0]) * 8

# all public small cases x seeds, bit compare vs base
bad = 0
for case in cases.PUBLIC:
    if case in ("bulk","mid","huge"): continue
    for seed in (3,7,19):
        blob = cases.blob(case, seed)
        o = out(); core.run(blob, o)
        ref = cases.base_run(blob)
        for i in range(8):
            if float(o[i]) != float(ref[i]):
                bad += 1
                print("BIT MISMATCH", case, seed, i, repr(o[i]), repr(ref[i]))
        ex = cases.exact_run(blob)
        for i in (2,3,4,5):
            a,b = float(o[i]), float(ex[i])
            if not (a==b or abs(a-b) <= 1e-12*max(abs(a),abs(b),1e-320)):
                bad += 1; print("EXACT MISMATCH", case, seed, i, a, b)
print("smoke bad =", bad)

# malformed codes
good = cases.blob("small",7)
L = int.from_bytes(good[12:16],"little")
tests = [
 (good[:20],40001),(good[:24+6],40001),(good[:-8],40001),
 (bytes(bytearray(good)[:0]+ (lambda b: (b.__setitem__(0,0), bytes(b))[1])(bytearray(good))),40002),
]
b=bytearray(good); b[0]=0; tests[3]=(bytes(b),40002)
b=bytearray(good); b[0]=4; tests.append((bytes(b),40002))
b=bytearray(good); b[4:8]=(0).to_bytes(4,"little"); tests.append((bytes(b),40003))
b=bytearray(good); b[12:16]=(0).to_bytes(4,"little"); tests.append((bytes(b),40003))
b=bytearray(good); b[24]=(L+1)&0xFF; tests.append((bytes(b),40003))
b=bytearray(good); b[8:12]=(1025).to_bytes(4,"little"); tests.append((bytes(b),40003))
tests += [(cases.pack([[1.0,float("nan"),2.0]]),40004),
          (cases.pack([[1.0,float("inf")]]),40004),
          (cases.pack([[-float("inf"),2.0]]),40004),
          (good+b"\x00\x00",40005)]
for blob,code in tests:
    try:
        core.run(blob, out()); print("NO RAISE", code); bad+=1
    except ValueError as e:
        if e.args[0]!=code: print("CODE", e.args[0], "expected", code); bad+=1
# reset
o=out(); core.run(good,o); exp=cases.base_run(good)
if any(float(o[i])!=float(exp[i]) for i in range(8)): print("RESET FAIL"); bad+=1
print("malformed+reset done, bad =", bad)
