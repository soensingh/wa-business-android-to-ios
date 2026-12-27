"""Best-effort protobuf / base64-protobuf pretty printer for reverse engineering."""
import base64

def pbdump(b, depth=0):
    """Best-effort protobuf decode -> list of (field, wiretype, value)."""
    out, p = [], 0
    def rv():
        nonlocal p
        r = s = 0
        while True:
            c = b[p]; p += 1
            r |= (c & 0x7F) << s; s += 7
            if c < 0x80: return r
    try:
        while p < len(b):
            k = rv(); f, w = k >> 3, k & 7
            if w == 0: out.append((f, rv()))
            elif w == 2:
                n = rv(); v = b[p:p+n]; p += n
                sub = pbdump(v, depth+1) if depth < 3 and n else None
                if sub is not None and all(isinstance(x, tuple) for x in sub) and sub:
                    try: v.decode('utf-8'); txt = True
                    except: txt = False
                    out.append((f, v.decode() if txt and v.isascii() and len(v) < 80 and b'\x00' not in v else sub))
                else:
                    try: out.append((f, v.decode()))
                    except: out.append((f, v.hex()[:80]))
            elif w == 1: out.append((f, b[p:p+8].hex())); p += 8
            elif w == 5: out.append((f, b[p:p+4].hex())); p += 4
            else: return None
        return out
    except Exception:
        return None

def show(v):
    if isinstance(v, bytes):
        d = pbdump(v)
        return f"<{len(v)}B pb={d}>" if d else f"<{len(v)}B {v[:40].hex()}>"
    if isinstance(v, str) and len(v) > 20 and v.endswith("=") or (isinstance(v, str) and len(v) > 40):
        try:
            raw = base64.b64decode(v, validate=True)
            d = pbdump(raw)
            if d: return f"b64pb={d}"
        except Exception: pass
    return repr(v)

