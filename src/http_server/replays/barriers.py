"""Colosseo (0B34, 156318) score coordinates and objective-line projections."""
import math
import re
import struct
from .format import require


def word(f):
    return format(struct.unpack('<I',struct.pack('<f',f))[0],'032b')[::-1]


def number(v, p):
    require(0<=p<=len(v)-32,'路障字段截断')
    return struct.unpack('<f',int(v[p:p+32][::-1],2).to_bytes(4,'little'))[0]


def packed(v,p):
    require(v[p-6:p]=='010001','路障快照结构不匹配')
    return number(v,p)


def point(v,p):
    return tuple(number(v,p+i) for i in (0,32,64))


def marker(v,x):
    pattern = '010001'+word(x)
    require(v.count(pattern)==1,'斗兽场路线锚点缺失或不唯一')
    return v.index(pattern)+6


class Barricades:
    """Slot 0 heads toward decreasing route distance (+X), slot 1 toward -X."""
    sides = ('right','left')
    direction = (-1,1)

    def __init__(self,path):
        self.path = path
        self.rows = [[],[]]
        self.checks = []
        self.robot_errors = []

    def project(self,i,meters):
        # Equal game progress corresponds to slightly unequal geometric distances.
        if meters <= self.checkpoint:
            return self.start[i]+self.direction[i]*meters/self.first[i]
        return self.gate[i]+self.direction[i]*(meters-self.checkpoint)/self.last[i]

    def save(self,t,i,z,opposite,robot=None):
        meters = (z-self.origin[i])*self.direction[i]
        require(-.001<=meters<=self.limit+.05,'路障越过计分范围')
        meters = min(self.limit,max(0.,meters))
        station = self.project(i,meters)
        # This additional vector is on the opposite lane, NOT the barrier XYZ.
        error = math.dist(opposite,self.path.at(self.project(1-i,meters)))
        require(error<.5, f'T{t} 对侧等距点不一致')
        self.checks.append(error)
        if robot is not None:
            self.robot_errors.append(abs(station-robot))
            require(self.robot_errors[-1]<.003, f'T{t} 推进线与大白不一致')
        prev = self.rows[i][-1] if self.rows[i] else None
        if prev:
            dt=t-prev[0]
            require(dt>=0 and abs(meters-prev[1])<=.042*dt+.002, f'T{t} 路障里程跳变')
            if prev[1]==round(meters,6):
                return
        peak = max(prev[2] if prev else 0.,meters)
        xyz = self.path.at(station)
        self.rows[i].append([t,round(meters,6),round(peak,6),round(station,6),
                            *(round(x,4) for x in xyz),round(z,6),*(round(x,4) for x in opposite)])

    def snapshot(self,t,v):
        # The measured 66.43179 and 161.62598 anchors identify two variable
        # groups. Only the offsets inside each group are fixed in these clips.
        a = marker(v,66.43179321289062)
        b = marker(v,161.6259765625)
        self.checkpoint = packed(v,a)
        self.gate = [packed(v,a-76),packed(v,a-38)]
        self.first = [packed(v,a+38),packed(v,a+76)]
        self.last = [packed(v,b-311),packed(v,b-273)]
        self.start = [packed(v,b-235),packed(v,b-197)]
        self.origin = [packed(v,b-38),packed(v,b)]
        self.limit = self.origin[0]
        span = packed(v,b-98)
        require(abs(span-self.origin[1]-self.limit)<.0001 and
                abs(self.origin[1]-self.origin[0]-22)<.001,'路障起点不对称')
        for i in range(2):
            require(0.98<self.first[i]<1.02 and .98<self.last[i]<1.02,'路障分段系数无效')
            require(abs(self.project(i,self.checkpoint)-self.gate[i])<.001,'路障检查点不一致')
            end = self.project(i,self.limit)
            require(abs(end-(1.45 if not i else self.path.total-1.45))<.002,'路障终点不一致')
        mark='00111111101000001110100010011111'
        require(v.count(mark)==1,'路障对照坐标组不唯一')
        ptr=v.index(mark)+len(mark)
        for i in range(2):
            self.save(t,i,packed(v,b+77+38*i),point(v,ptr+127*i))

    def delta(self,t,v,robot):
        # Only accept a changed score adjacent to the paired robot distance
        # and accompanied by its opposite-lane vector. Free travel updates
        # have no wall value and do not change either record.
        p = v.find('00001'+word(robot))
        if p<37 or v[p-37:p-32]!='00001':
            return
        z=number(v,p-32)
        i=0 if z<=self.origin[0] else 1
        d=(z-self.origin[i])*self.direction[i]
        require(-.001<=d<=self.limit+.05, f'T{t} 不能确定路障方向')
        target=self.path.at(self.project(1-i,d))
        options=[]
        for match in re.finditer('(?=11111[01]{96})',v[:p-37]):
            pt=point(v,match.start()+5)
            if math.dist(pt,target)<.5:
                options.append(pt)
        require(len(options)==1,f'T{t} 没有唯一的对侧等距点')
        self.save(t,i,z,options[0],robot)

    def result(self):
        require(all(self.rows),'起始快照缺少路障')
        return dict(right=self.rows[0],left=self.rows[1],limit=self.limit,gate=self.checkpoint,
                    origins=self.start,checkpoints=self.gate,
                    audit=dict(vectors=len(self.checks),maxVectorError=round(max(self.checks),5),
                               contacts=len(self.robot_errors),
                               maxContactError=round(max(self.robot_errors,default=0.),7)))
