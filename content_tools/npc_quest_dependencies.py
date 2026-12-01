"""Validate NPC race restrictions against the player races of its quests."""
from __future__ import annotations


class ContentError(ValueError):
    pass


# NPC_RACE_UNKNOWN is the server's neutral NPC race. CGNPCTalkHandler applies
# cross-race rejection only to the three faction-specific NPC race values.
NPC_SUPPORTED_PLAYER_RACES = {
    0: frozenset({0}),        # NPC_RACE_SLAYER
    1: frozenset({1}),        # NPC_RACE_VAMPIRE
    2: frozenset({2}),        # NPC_RACE_OUSTERS
    3: frozenset(),           # NPC_RACE_MONSTER
    4: frozenset({0, 1, 2}),  # NPC_RACE_UNKNOWN (neutral)
}


def validate_npc_quest_race_compatibility(
    npc_race: int, quest_races: set[int] | list[int] | tuple[int, ...]
) -> dict[str, object]:
    """Ensure every quest race can reach its quest-giving NPC.

    The server filters possible quests by player race after the NPC dialogue
    opens. This check catches the earlier interaction gate that can prevent
    cross-faction players from ever reaching that quest filtering step.
    """
    if npc_race not in NPC_SUPPORTED_PLAYER_RACES:
        raise ContentError(f"NPC race {npc_race} is outside the server NPC race enum")
    races = frozenset(quest_races)
    if any(race not in (0, 1, 2) for race in races):
        raise ContentError(f"quest race set contains unsupported player races: {sorted(races)}")
    unsupported = races - NPC_SUPPORTED_PLAYER_RACES[npc_race]
    if unsupported:
        raise ContentError(
            f"NPC race {npc_race} blocks quest player race(s) {sorted(unsupported)} "
            "before quest selection")
    return {"npc_race": npc_race, "quest_races": sorted(races),
            "supported_player_races": sorted(NPC_SUPPORTED_PLAYER_RACES[npc_race])}
