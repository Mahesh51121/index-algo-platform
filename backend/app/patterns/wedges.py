from app.core.enums import Direction
from app.patterns.triangles import ChannelPattern


class RisingWedge(ChannelPattern):
    id, name, kind, bias = "PAT-14", "Rising Wedge", "rising_wedge", Direction.SHORT


class FallingWedge(ChannelPattern):
    id, name, kind, bias = "PAT-15", "Falling Wedge", "falling_wedge", Direction.LONG
