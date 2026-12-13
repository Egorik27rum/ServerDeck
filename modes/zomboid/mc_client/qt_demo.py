"""Offline samples for the Project Zomboid workspace."""

from .pz_ini import PROFILE_TEMPLATE

DIRECTORIES = ()
FILES = {
    "servertest.ini": PROFILE_TEMPLATE.format(name="Knox County"),
    "servertest_SandboxVars.lua": """SandboxVars = {
    VERSION = 6,
    Zombies = 3,
    DayLength = 3,
    StartMonth = 7,
    StartDay = 9,
}
""",
    "servertest_spawnregions.lua": """function SpawnRegions()
    return {
        { name = "Muldraugh, KY", file = "media/maps/Muldraugh, KY/spawnpoints.lua" },
    }
end
""",
}
LOG = (
    ("18:41:06", "SSH", "pz-termux · Termux ARM64"),
    ("18:41:08", "INFO", "Project Zomboid Build 42 · NoSteam"),
    ("18:41:12", "INFO", "Server started on UDP 16261"),
    ("18:42:56", "INFO", "Players connected (2): Rose, Morgan"),
)
