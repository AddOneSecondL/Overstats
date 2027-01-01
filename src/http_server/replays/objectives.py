"""Calibrated objective tracks for complete matches. Input is verified in memory."""
import bisect
import json
import math
import re
import struct
from collections import defaultdict
from pathlib import Path

from . import motion as m
from .barriers import Barricades
from .format import require
from .stream import decode_record

MAPS = {1713:'国王大道', 4140:'霓虹枢纽', 2868:'斗兽场',
        2018:'釜山',1207:'尼泊尔',3603:'新渣客城'}
BUILD = 156318
ROUTES = json.loads((Path(__file__).with_name('paths.json')).read_bytes())


def f32(v, i):
    return struct.unpack('<f', struct.pack('<I', bit(v,i)))[0]


def scalar(v, num):
    p = v.find(tag(num))
    if p < 0:
        return None
    mode = v[p+18:p+22]
    if mode == '0001' and p+54 <= len(v):
        return f32(v,p+22)
    if mode in ('1010','0110'):
        return bit(v,p+22,4 if mode=='1010' else 8)
    if mode == '1000':
        return 0
    return None


class Path3D:
    """Piecewise cubic segments. Retain the game's segment lengths, invert sampled arc length."""
    def __init__(self, map_id):
        spec = ROUTES[str(map_id)]
        self.seg = spec['path']
        self.dist = [0.]
        self.tables = []
        for i, (length,*_) in enumerate(self.seg):
            self.dist.append(self.dist[-1]+length)
            table = [0.]
            p = self.eval(i,0)
            for j in range(1,129):
                q = self.eval(i,j/128)
                table.append(table[-1]+math.dist(p,q))
                p = q
            self.tables.append(table)
        self.total = self.dist[-1]
        self.cp = self.dist[spec['checkpoint']] if spec['checkpoint'] else None

    def eval(self, i, u):
        return tuple(((a*u+b)*u+c)*u+d for a,b,c,d in zip(*self.seg[i][1:]))

    def at(self, q):
        q = min(self.total,max(q,0))
        i = min(len(self.seg)-1,bisect.bisect_right(self.dist,q)-1)
        tab = self.tables[i]
        local = (q-self.dist[i])/self.seg[i][0]*tab[-1]
        j = max(0,min(127,bisect.bisect_right(tab,local)-1))
        u = (j+(local-tab[j])/(tab[j+1]-tab[j]))/128
        return self.eval(i,u)

    def sample(self,t,q):
        return [t,round(q,6),*(round(x,4) for x in self.at(q))]

    def line(self):
        return [self.sample(0,self.total*i/512)[1:] for i in range(513)]


def bit(v, i, n=32):
    return int(v[i:i+n][::-1], 2) if 0 <= i and i+n <= len(v) else None


def extract(data, entry):
    """Re-read just the entry header. Frame is separate from movement and actions."""
    b = m.Reader(data, entry.start, entry.end)
    b.obj()
    if b.g():
        count = b.g(32)
        if count:
            notice = entry.notices[count-1]
            b.p = notice['bit_offset'] + notice['bit_length']
    require(b.g(), '缺少属性块')
    b.take(1)
    require((b.v(16, 24, 32), b.v()) == (entry.frame, entry.gap), '属性块头不匹配')
    if b.g():
        b.v(4, 8, 16)
        b.take(1)
    n = b.v()
    pos = b.p
    b.take(n)
    return pos, data[pos:b.p]


def tag(n):
    return '10'+format(n,'016b')[::-1]


def blob(s):
    return s.data[s.p:s.end] if s else ''


def category(c, v, mode):
    if not c:
        return None
    if c[0]=='0':
        if mode in (23,109):
            try:
                if m.creation(m.Reader(c))[0]==0x16b2:
                    return 'controller'
            except m.Invalid:
                pass
        return None
    if tag(7583)+'0001' in v and tag(479) in v:
        return 'cart'
    if tag(9866) in v and tag(9900) in v:
        return 'capture'
    return None


def capture(samples, start, end):
    # 9866 is current progress. 9900 can lag behind during a recapture or decay.
    result = [[start,0.]]
    for t,k,v in samples:
        if k or t<start or t>end:
            continue
        x = scalar(v,9866)
        if x is None:
            continue
        if tag(9867) in v and tag(9900) in v and tag(9876) in v and x==0:
            result.append([t,100.])
            return result
        if 0 <= x < 1:
            result.append([t,round(x*100,5)])
    return result


def payload(samples, path):
    result, checks, mirrored = [],0,0
    best = 0
    for t,key,v in samples:
        q = scalar(v,479)
        if q is None:
            continue
        if key:
            total = scalar(v,7583)
            require(total is not None and abs(total-path.total)<.002,'路线长度与快照不同')
            if result:
                require(abs(result[-1][1]-q)<.001, f'T{t} 里程与关键帧不同')
                checks += 1
        frac = scalar(v,7926)
        best = max(best,q) if q else 0
        # 7926 tracks the round record, even when the cart rolls backwards.
        if frac is not None and 0 < frac <= 1:
            tol = .04 if frac==1 else .002
            require(abs(best-frac*path.total)<tol, f'T{t} 最远里程与比例不同 {best} {frac}')
            mirrored += 1
        require(0<=q<=path.total+.05, f'T{t} 里程超出路线')
        if result and result[-1][1] == round(q,6):
            continue
        if result and q != 0:
            dt = t-result[-1][0]
            require(abs(q-result[-1][1])<=dt*.04+.001,f'T{t} 里程跳变')
        result.append([*path.sample(t,q),round(best,6)])
    require(result and checks and mirrored,'缺少交叉校验')
    return result,dict(snapshots=checks,fractions=mirrored)


def control(samples, flash=False):
    # Controller tail signals one point earned. Large messages also carry
    # countdowns, ownership changes and overtime, which do not imply an increment.
    marks = ('10110100','01110100') if flash else ('01011100','11011100')
    score = [0,0]
    data,ends = [],[]
    for t,key,v in samples:
        if key or not v.endswith(tuple('1010101000101000'+m for m in marks)):
            continue
        team = marks.index(v[-8:])
        score[team] += 1
        data.append([t,len(ends)+1,*score])
        if score[team] == 100:
            ends.append(data[-1])
            score = [0,0]
    require(ends and score==[0,0],'占点计分记录不完整')
    return data,ends


def contest(series, start, end, flash):
    """A capture meter can reset to zero in the same tick that control changes."""
    key = '1010101000101000'+('00110100' if flash else '11110100')
    changes = {t for (kind,_),rows in series.items() if kind=='controller'
               for t,k,v in rows if not k and v.endswith(key) and start<=t<=end}
    progress = {}
    confirmed = set()
    for (kind,_),rows in series.items():
        if kind!='capture':
            continue
        for t,k,v in rows:
            if k or not start<=t<=end:
                continue
            x = scalar(v,9866)
            if x is None or not 0<=x<=1:
                continue
            p = v.find(tag(9876))
            if p>=0 and v[p+24:p+26]=='00' and x==0 and t in changes:
                confirmed.add(t)
                progress[t] = 100.
                progress[t+1] = 0.
            else:
                progress[t] = max(progress.get(t,0.),round(100*x,5))
    require(changes and changes==confirmed,'据点归属变化未通过双重验证')
    return [[t,value,t in changes] for t,value in sorted(progress.items())]


FLOAT_MARK = re.compile(r'(?=0001[01]{32})')


def push_distance(v, total, hint=None):
    # The running robot changes distance even when the barrier stays behind.
    # Full frames separate this pair. Deltas normally put it 37 bits apart.
    floats = [(m.start()+4,f32(v,m.start()+4)) for m in FLOAT_MARK.finditer(v)]
    hits = {d for i,d in floats if .1 < d < total
            for j,f in floats if j>i and abs(d/total-f)<1e-6}
    if len(hits) > 1 and hint in hits:
        # Close to the midpoint a fixed path station can round to the
        # same fraction. Only the coordinate field follows the lane scores.
        return hint
    require(len(hits)<=1,'机器人里程不唯一')
    return next(iter(hits),None)


def frames(segments, mode):
    ids = {}
    for raw in segments:
        for r,data in m.payloads(raw):
            key = int(r['keyframe'])
            entries,_ = decode_record(data,r)
            for e in entries:
                if e.oid>>29!=4 or e.frame is None or (not key and e.oid not in ids):
                    continue
                v = extract(data,e)[1]
                if key and e.oid not in ids:
                    kind = category(blob(e.create),v,mode)
                    if kind:
                        ids[e.oid] = kind
                if e.oid in ids and v:
                    yield ids[e.oid],e.oid&0x1fffffff,r['field04'],key,v


def build(segments, mid, mode, spans):
    if mode in (64, 297) and mid == 2868:
        return push(segments)
    require(spans, "缺少回合时间")
    out = dict(start=spans[0][0],end=spans[-1][1],rounds=spans)
    series = defaultdict(list)
    for kind,oid,t,key,v in frames(segments, mode):
        series[kind,oid].append((t,key,v))

    def pick(key):
        rows = [v for (kind,_),v in series.items() if key==kind]
        require(len(rows)==1, f'{key} 实体不唯一')
        return rows[0]
    if mode in (23,109):
        points,ends = control(pick('controller'),mode==109)
        if mode==23:
            require(len(ends)==len(spans) and all(a<=e[0]<=b for (a,b),e in zip(spans,ends)),'回合计分不一致')
        out.update(kind='flash' if mode==109 else 'control',score=points,results=ends,
                   contest=contest(series,out['start'],out['end'],mode==109))
    else:
        require(mode in (22,295),'未验证的模式')
        path = Path3D(mid)
        track,audit = payload(pick('cart'),path)
        caps = [capture(pick('capture'),s,e) for s,e in spans]
        out.update(kind='escort',track=track,total=path.total,checkpoint=path.cp,line=path.line(),
                   capture=caps,audit=audit)
    return out


def push(segments):
    path = Path3D(2868)
    walls = Barricades(path)
    entity = None
    track = []
    start = None
    for r,data in (pair for raw in segments for pair in m.payloads(raw)):
        t = r['field04']
        if start is None:
            start=t
        entries,_=decode_record(data,r)
        for e in entries:
            if e.frame is None or (e.oid!=entity and not r['keyframe']):
                continue
            if e.oid!=entity and not blob(e.create).startswith('1'):
                continue
            v = extract(data,e)[1]
            if r['keyframe']:
                length=scalar(v,7583)
                if not length or abs(length-path.total)>.002:
                    continue
                require(entity in (None,e.oid),'大白路线实体不唯一')
                entity=e.oid
                walls.snapshot(t,v)
            if not walls.ready:
                if not r['keyframe']:
                    midpoint = walls.activate(t,v)
                    if midpoint is not None:
                        track.append(path.sample(t,midpoint))
                continue
            distance=push_distance(v,path.total,walls.hint if r['keyframe'] else None)
            if distance is None:
                continue
            if track:
                dt = t-track[-1][0]
                require(abs(distance-track[-1][1])<=dt*.082+.001,'机器人轨迹跳变')
            if not r['keyframe']:
                walls.delta(t,v,distance)
            track.append(path.sample(t,distance))
    require(track and track[0][0] == (walls.unlock_tick if walls.unlock_tick is not None else start),
            '起始快照没有可核实的机器人里程')
    return dict(kind='push',start=start,end=t,
                total=path.total,line=path.line(),track=track,walls=walls.result())
