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

def _row_details(data: bytes, off: int) -> tuple[bytes, tuple[int, ...], int]:
    name_size=_u32(data, off); off+=4
    if name_size > 4096 or off+name_size > len(data): raise ContentError('invalid creature name')
    name=data[off:off+name_size]; off+=name_size
    count=_u32(data, off); off+=4
    if count > 256 or off+count*4 > len(data): raise ContentError('invalid sprite type list')
    sprites=struct.unpack_from(f'<{count}i', data, off) if count else ()
    off+=count*4
    if off+2 > len(data): raise ContentError('truncated creature tribe')
    tribe=data[off+1]
    return name, tuple(sprites), tribe

def creature_entry(data: bytes, creature_id: int) -> dict[str, object]:
    """Read the client table row selected by an NPC/creature wire identity."""
    if len(data)<4: raise ContentError('Creature.inf is too short')
    count=_u32(data,0)
    if creature_id < 0 or creature_id >= count: raise ContentError(f'creature id {creature_id} outside table size {count}')
    off=4
    for index in range(count):
        start=off; off=_row_end(data,off)
        if index==creature_id:
            name,sprites,tribe=_row_details(data,start)
            return {'id':index,'name':name,'sprite_types':sprites,'tribe':tribe}
    raise ContentError(f'creature id {creature_id} is unavailable')

def iter_creature_entries(data: bytes):
    """Yield client identity rows without retaining redundant row properties."""
    if len(data) < 4: raise ContentError('Creature.inf is too short')
    count = _u32(data, 0)
    if count > 100000: raise ContentError(f'invalid creature count {count}')
    off = 4
    for index in range(count):
        start = off
        off = _row_end(data, off)
        name, sprites, tribe = _row_details(data, start)
        yield {'id': index, 'name': name, 'sprite_types': sprites, 'tribe': tribe}

def creature_record(data: bytes, creature_id: int) -> bytes:
    """Return the exact serialized row for auditing template associations."""
    if len(data)<4: raise ContentError('Creature.inf is too short')
    count=_u32(data,0)
    if creature_id < 0 or creature_id >= count: raise ContentError(f'creature id {creature_id} outside table size {count}')
    off=4
    for index in range(count):
        start=off; off=_row_end(data,off)
        if index==creature_id:
            return data[start:off]
    raise ContentError(f'creature id {creature_id} is unavailable')

def replace_reserved_creature(source: bytes, creature_id: int, name: str,
                              template_index: int, sprite_type: int,
                              expected_placeholder_name: bytes=b'.',
                              expected_placeholder_sprite: int=555) -> bytes:
    """Fill a known unused client Creature.inf identity with a matching NPC row.

    The legacy GCAddNPC handler uses NPCID as a Creature.inf index and ignores
    the packet's SpriteType for selecting the creature table row. Replacing a
    verified reserved row keeps the server NPCID and client appearance aligned.
    """
    if len(source)<4: raise ContentError('Creature.inf is too short')
    count=_u32(source,0)
    if count > 100000: raise ContentError(f'invalid creature count {count}')
    if creature_id < 0 or creature_id >= count: raise ContentError(f'creature id {creature_id} outside table size {count}')
    if template_index < 0 or template_index >= count: raise ContentError('template row outside creature table')
    off=4; starts=[]; ends=[]
    for _ in range(count):
        starts.append(off); off=_row_end(source,off); ends.append(off)
    pad=source[off:]
    if len(pad)!=255 or any(pad): raise ContentError(f'unrecognized Creature.inf tail ({len(pad)} bytes)')
    old_name,old_sprites,old_tribe=_row_details(source,starts[creature_id])
    if old_name != expected_placeholder_name or old_sprites != (expected_placeholder_sprite,) or old_tribe != 1:
        raise ContentError(f'creature id {creature_id} is not the expected reserved placeholder')
    _,template_sprites,template_tribe=_row_details(source,starts[template_index])
    if not template_sprites or template_sprites[0] != sprite_type or template_tribe != 2:
        raise ContentError(f'template {template_index} is not an NPC row for sprite type {sprite_type}')
    name_bytes=name.encode('cp949')
    template=source[starts[template_index]:ends[template_index]]
    template_name_size=_u32(template,0)
    replacement=struct.pack('<I',len(name_bytes))+name_bytes+template[4+template_name_size:]
    start,end=starts[creature_id],ends[creature_id]
    # Retain the complete reserved append area; append_creature consumes it
    # after this fixed-index row has been replaced.
    return source[:start]+replacement+source[end:off]+pad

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
