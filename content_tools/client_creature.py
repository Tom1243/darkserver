"""Append a client Creature.inf entry while retaining the source table records."""
from __future__ import annotations
import struct
from pathlib import Path

class ContentError(ValueError):
    pass

def _u32(data: bytes, off: int) -> int:
    if off + 4 > len(data): raise ContentError(f"truncated Creature.inf at {off}")
    return struct.unpack_from('<I', data, off)[0]

def _row_end(data: bytes, off: int) -> int:
    n = _u32(data, off); off += 4
    if n > 4096 or off+n > len(data): raise ContentError('invalid creature name')
    off += n
    count = _u32(data, off); off += 4
    if count > 256 or off+count*4 > len(data): raise ContentError('invalid sprite type list')
    sprites = struct.unpack_from(f'<{count}i', data, off) if count else ()
    off += count*4
    if off+3 > len(data): raise ContentError('truncated creature header')
    tribe = data[off+1]; off += 5
    if tribe in (0, 3): actions=35
    elif tribe == 1: actions=18 if sprites and sprites[0] == 204 else 11
    elif tribe in (2,): actions=11
    elif tribe in (4,5): actions=18
    else: raise ContentError(f'unknown creature tribe {tribe}')
    off += 4+4+2+4+1+4+4+4+2+2 + actions*2 + actions*4
    if off+1 > len(data): raise ContentError('truncated creature body')
    exists=data[off]; off+=1
    if exists: off += 23
    if off > len(data): raise ContentError('truncated creature record')
    return off

def append_creature(source: bytes, name: str='Mang', template_index: int=104) -> bytes:
    if len(source)<4: raise ContentError('Creature.inf is too short')
    count=_u32(source,0)
    if count > 100000: raise ContentError(f'invalid creature count {count}')
    off=4; starts=[]; ends=[]
    for _ in range(count):
        starts.append(off); off=_row_end(source,off); ends.append(off)
    pad=source[off:]
    if len(pad)!=255 or any(pad): raise ContentError(f'unrecognized Creature.inf tail ({len(pad)} bytes)')
    if template_index >= count: raise ContentError('template row outside creature table')
    original=source[starts[template_index]:ends[template_index]]
    name_bytes=name.encode('cp949')
    old_len=_u32(original,0)
    row=struct.pack('<I',len(name_bytes))+name_bytes+original[4+old_len:]
    if len(row)>len(pad): raise ContentError('not enough reserved table padding')
    return struct.pack('<I',count+1)+source[4:off]+row+pad[:len(pad)-len(row)]

def append_quest_info(source: bytes, quests: list[tuple[int,str,int]]) -> bytes:
    if len(source)<8: raise ContentError('QuestInfo.inf is too short')
    version,count=struct.unpack_from('<II',source)
    off=8; ids=set()
    for _ in range(count):
        if off+9+8+1+4+2+4 > len(source): raise ContentError('truncated quest record')
        qid=struct.unpack_from('<I',source,off+1)[0]; ids.add(qid); off+=9+8+1+4+2
        n=_u32(source,off);off+=4+n
        if off>len(source): raise ContentError('truncated quest name')
    if off != len(source): raise ContentError('unexpected QuestInfo.inf tail')
    additions=bytearray()
    for qid,title,goal in quests:
        if qid in ids: raise ContentError(f'quest id {qid} already exists in client table')
        ids.add(qid); text=title.encode('cp949')
        additions += struct.pack('<BII',0,qid,3600)
        additions += struct.pack('<II',0,249) + struct.pack('<BIBB',0,goal,0,0)
        additions += struct.pack('<I',len(text))+text
    return struct.pack('<II',version,count+len(quests))+source[8:]+additions
