import ctypes, random, sys, array, math
sys.path.insert(0, "/home/gyr/feedback/uid77113/q25_padmask")
import cases

lib = ctypes.CDLL("/home/gyr/feedback/uid77113/work_pm/pm_core_asan.so")
lib.pm_run.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_void_p]
lib.pm_run.restype = ctypes.c_int

def pm(blob):
    out = (ctypes.c_double*8)()
    rc = lib.pm_run(blob, len(blob), ctypes.addressof(out))
    return rc, list(out)

def assemble(rows_per_batch, ver, scale, width=None):
    K=len(rows_per_batch); B=len(rows_per_batch[0]); L=width or 1
    for batch in rows_per_batch:
        for r in batch:
            if len(r)>L: L=len(r)
    out=bytearray(__import__("struct").pack("<BBHIII",ver,0,0,K,B,L))
    out += __import__("struct").Struct("<d").pack(float(scale))
    w=(1,2,4)[ver-1]
    for batch in rows_per_batch:
        for r in batch: out += len(r).to_bytes(w,"little")
    pad=b"\x00"*(L*8)
    for batch in rows_per_batch:
        for r in batch:
            ln=len(r); out += b"".join(__import__("struct").Struct("<d").pack(v) for v in r)
            out += pad[ln*8:]
    return bytes(out)

checked=0
# public corpus many seeds
for case in cases.PUBLIC:
    for seed in range(25):
        blob=cases.blob(case,seed)
        rc,o=pm(blob); checked+=1
        assert rc==0,(case,seed,rc)
        ref=cases.base_run(blob)
        assert all(o[i]==float(ref[i]) for i in range(8)), (case,seed,o,ref)
# random matrix incl malformed-ish extremes
rnd=random.Random(7)
for ver in (1,2,3):
    for t in range(300):
        K=rnd.randint(1,5); B=rnd.randint(1,6); L=rnd.randint(1,120)
        mode=rnd.choice(("rand","full","empty","mixed","canc"))
        scale=rnd.choice((1.0,1e300,1e-300,-7.5,1e-10))
        rows=[]
        for k in range(K):
            batch=[]
            for i in range(B):
                if mode=="full": ln=L
                elif mode=="empty": ln=0
                elif mode=="mixed": ln=0 if i%2 else L
                elif mode=="canc": ln=rnd.randint(0,L)
                else: ln=rnd.randint(0,L)
                if mode=="canc":
                    pool=(1e16,1.0,-1e16,3.0,1e-16,-3.0,0.0)
                    vals=[rnd.choice(pool) for _ in range(ln)]
                else:
                    vals=[rnd.uniform(-2,2) for _ in range(ln)]
                batch.append(vals)
            rows.append(batch)
        blob=assemble(rows,ver,scale)
        rc,o=pm(blob); checked+=1
        assert rc==0,(ver,t,rc)
        ref=cases.base_run(blob)
        assert all(o[i]==float(ref[i]) for i in range(8)), ("rand",ver,t,o,ref)
# malformed battery
good=cases.blob("small",7)
bads=[good[:20],good[:27],good[:-8],good+b"\x00",good+b"\x00"*7]
b=bytearray(good); b[0]=0; bads.append(bytes(b))
b=bytearray(good); b[0]=255; b[4:8]=(0).to_bytes(4,"little"); bads.append(bytes(b))
b=bytearray(good); b[8:12]=(1025).to_bytes(4,"little"); b+=b"\x00"; bads.append(bytes(b))
L=int.from_bytes(good[12:16],"little")
b=bytearray(good); b[24]=(L+1)&0xff; bads.append(bytes(b))
for v in (float("nan"),float("inf"),float("-inf")):
    bads.append(cases.pack([[1.0,v,2.0]]))
for blob in bads:
    rc,o=pm(blob); checked+=1
    try:
        cases.base_run(blob); expected=0
    except ValueError as e:
        expected=e.args[0]
    assert rc==expected,(rc,expected,blob[:8].hex())
# boundary big dims (small data)
for ver,(K,B,L) in ((1,(1024,1,1)),(2,(1,1024,1)),(3,(1,1,4096)),(3,(1024,1024,1))):
    rows=[[[rnd.uniform(-1,1) for _ in range(rnd.randint(0,L))] for _ in range(B)] for _ in range(K)]
    blob=assemble(rows,ver,1.0,L)
    rc,o=pm(blob); checked+=1
    assert rc==0,(ver,K,B,L,rc)
    ref=cases.base_run(blob)
    assert all(o[i]==float(ref[i]) for i in range(8)),"boundary"
print("ASAN DRIVER OK, blobs checked:",checked)
