"""Offline DEX method/call reference index, not a control-flow verifier.
Reference: https://source.android.com/docs/core/runtime/dalvik-bytecode
No device access or execution of analyzed code.
"""
import struct, hashlib, zlib, zipfile, re, json, argparse

# Standard DEX instruction sizes in 16-bit units; unused/quickened refused.
WIDTH={}
for n, groups in {1:[(0,1),(4,4),(7,7),(10,18),(29,30),(33,33),(39,40),(123,143),(176,207)],2:[(2,2),(5,5),(8,8),(19,19),(21,22),(25,26),(28,28),(31,32),(34,35),(41,41),(45,61),(68,109),(144,175),(208,226),(254,255)],3:[(3,3),(6,6),(9,9),(20,20),(23,23),(27,27),(36,38),(42,44),(110,114),(116,120),(252,253)],4:[(250,251)],5:[(24,24)]}.items():
    for a,b in groups: WIDTH.update({i:n for i in range(a,b+1)})

def instructions(words):
    p=0
    while p<len(words):
        v=words[p]; op=v&255
        if op==0 and v:
            if p+2>len(words): raise ValueError('truncated payload')
            k=words[p+1]
            if v==0x100: n=4+2*k
            elif v==0x200: n=2+4*k
            elif v==0x300:
                if p+4>len(words): raise ValueError('truncated array')
                if k not in (1,2,4,8): raise ValueError('invalid array width')
                n=4+(k*(words[p+2]+(words[p+3]<<16))+1)//2
            else: raise ValueError('unknown payload')
            if p%2: raise ValueError('unaligned payload')
        else:
            n=WIDTH.get(op,0)
        if not n or p+n>len(words): raise ValueError('unknown/truncated instruction')
        yield p,op,words[p:p+n]
        p+=n

class Dex:
    def __init__(self,b):
        self.b=b
        if len(b)<112 or b[:4]!=b'dex\n' or b[4:8] not in (b'035\0',b'037\0',b'038\0',b'039\0',b'040\0'): raise ValueError('DEX version')
        if self.u32(32)!=len(b) or self.u32(36)!=112 or self.u32(40)!=0x12345678: raise ValueError('DEX header')
        if hashlib.sha1(b[32:]).digest()!=b[12:32] or zlib.adler32(b[12:])&0xffffffff!=self.u32(8): raise ValueError('DEX integrity')
        self.strings=[self.string(self.u32(p)) for p in self.table(56,4)]
        self.types=[self.strings[self.u32(p)] for p in self.table(64,4)]
        self.protos=[]
        for p in self.table(72,12):
            _,ret,params=struct.unpack_from('<III',b,p)
            args=[] if not params else [self.types[self.u16(params+4+2*i)] for i in range(self.u32(params))]
            self.protos.append('('+''.join(args)+')'+self.types[ret])
        self.methods=[]
        for p in self.table(88,8):
            c,t,s=struct.unpack_from('<HHI',b,p)
            self.methods.append(self.types[c]+'->'+self.strings[s]+self.protos[t])
    def u32(self,p): return struct.unpack_from('<I',self.b,p)[0]
    def u16(self,p): return struct.unpack_from('<H',self.b,p)[0]
    def table(self,p,w):
        n,o=struct.unpack_from('<II',self.b,p)
        if n>1000000 or o+n*w>len(self.b): raise ValueError('table bounds')
        return range(o,o+n*w,w)
    def leb(self,p):
        x=0
        for i in range(5):
            c=self.b[p];p+=1;x|=(c&127)<<(7*i)
            if not c&128:
                if x>0xffffffff: raise ValueError('uleb overflow')
                return x,p
        raise ValueError('uleb length')
    def string(self,p):
        _,p=self.leb(p); end=self.b.index(0,p)
        # Preserve ASCII identifiers; non-ASCII MUTF8 may display replacement characters.
        return self.b[p:end].decode('utf8',errors='replace')
    def definitions(self):
        for c in self.table(96,32):
            p=self.u32(c+24)
            if not p: continue
            counts=[]
            for _ in range(4): v,p=self.leb(p);counts.append(v)
            if sum(counts)>1000000: raise ValueError('class count')
            for _ in range(sum(counts[:2])):
                for i in range(2): _,p=self.leb(p)
            for count in counts[2:]:
                idx=0
                for _ in range(count):
                    d,p=self.leb(p);idx+=d; flags,p=self.leb(p); code,p=self.leb(p)
                    name=self.methods[idx]
                    if not name.startswith(self.types[self.u32(c)]+'->'): raise ValueError('class mismatch')
                    yield name,flags,code
    def refs(self,code):
        if not code: return [],[]
        n=self.u32(code+12)
        if n>1000000 or code+16+2*n>len(self.b): raise ValueError('code bounds')
        words=struct.unpack_from('<'+'H'*n,self.b,code+16)
        calls=[]; strings=[]
        for p,o,w in instructions(words):
            if o in (*range(110,115),*range(116,121),250,251): calls.append((p,self.methods[w[1]]))
            elif o in (26,27): strings.append((p,self.strings[w[1] if o==26 else w[1]+(w[2]<<16)]))
        return calls,strings

def index_jar(path,pattern):
    rows=[]
    with zipfile.ZipFile(path) as z:
        for entry in z.infolist():
            if not re.fullmatch(r'classes(?:[2-9]|[1-9][0-9]+)?\.dex',entry.filename): continue
            if entry.file_size>64*1024*1024: raise ValueError('DEX size')
            d=Dex(z.read(entry))
            for name,flags,code in d.definitions():
                if not re.search(pattern,name,re.I): continue
                calls,strings=d.refs(code)
                rows.append(dict(method=name,access_flags=flags,has_code=bool(code),calls=calls,strings=strings))
    return rows

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('jar');p.add_argument('pattern');a=p.parse_args();print(json.dumps(index_jar(a.jar,a.pattern),indent=2))
