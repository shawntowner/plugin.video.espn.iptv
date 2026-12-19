"""Supported sports and leagues registry for TheSportsDB v2 API."""

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass(frozen=True)
class LeagueConfig:
    """Metadata and TheSportsDB v2 identifiers for a single league."""

    key: str
    name: str
    short_name: str
    sport: str
    sportsdb_league_id: str = ""
    sportsdb_league_name: str = ""
    sportsdb_sport: str = ""
    kind: str = "team"  # "team", "golf", "motorsport"
    default_duration_minutes: int = 180
    fallback_broadcasts: List[str] = field(default_factory=list)
    league_keywords: List[str] = field(default_factory=list)
    logo_url: str = ""


LEAGUES: List[LeagueConfig] = [
    # Major US Sports
    LeagueConfig(
        key="nfl",
        name="NFL",
        short_name="NFL",
        sport="football",
        sportsdb_league_id="4391",
        sportsdb_league_name="NFL",
        sportsdb_sport="American Football",
        kind="team",
        default_duration_minutes=210,
        league_keywords=["nfl", "nfl sunday ticket", "sunday ticket"],
    ),
    LeagueConfig(
        key="nba",
        name="NBA",
        short_name="NBA",
        sport="basketball",
        sportsdb_league_id="4387",
        sportsdb_league_name="NBA",
        sportsdb_sport="Basketball",
        kind="team",
        default_duration_minutes=165,
        league_keywords=["nba", "nba league pass", "league pass"],
    ),
    LeagueConfig(
        key="wnba",
        name="WNBA",
        short_name="WNBA",
        sport="basketball",
        sportsdb_league_id="4516",
        sportsdb_league_name="WNBA",
        sportsdb_sport="Basketball",
        kind="team",
        default_duration_minutes=135,
        league_keywords=["wnba", "wnba league pass"],
    ),
    LeagueConfig(
        key="mlb",
        name="MLB",
        short_name="MLB",
        sport="baseball",
        sportsdb_league_id="4424",
        sportsdb_league_name="MLB",
        sportsdb_sport="Baseball",
        kind="team",
        default_duration_minutes=195,
        league_keywords=["mlb", "mlb.tv", "mlb extra innings"],
    ),
    LeagueConfig(
        key="nhl",
        name="NHL",
        short_name="NHL",
        sport="hockey",
        sportsdb_league_id="4380",
        sportsdb_league_name="NHL",
        sportsdb_sport="Ice Hockey",
        kind="team",
        default_duration_minutes=165,
        league_keywords=["nhl", "nhl center ice", "espn+"],
    ),
    LeagueConfig(
        key="ncaaf",
        name="NCAA Football",
        short_name="NCAAF",
        sport="football",
        sportsdb_league_id="4479",
        sportsdb_league_name="NCAA Division 1",
        sportsdb_sport="American Football",
        kind="team",
        default_duration_minutes=210,
        league_keywords=["ncaaf", "cfb", "college football"],
    ),
    LeagueConfig(
        key="ncaab",
        name="NCAA Men's Basketball",
        short_name="NCAAB",
        sport="basketball",
        sportsdb_league_id="4607",
        sportsdb_league_name="NCAA Division I Basketball Mens",
        sportsdb_sport="Basketball",
        kind="team",
        default_duration_minutes=135,
        league_keywords=["ncaab", "ncaam", "cbb", "college basketball"],
    ),
    LeagueConfig(
        key="ncaaw",
        name="NCAA Women's Basketball",
        short_name="NCAAW",
        sport="basketball",
        sportsdb_league_id="",  # Resolved dynamically from /all/leagues if listed
        sportsdb_league_name="NCAA Division I Basketball Women",
        sportsdb_sport="Basketball",
        kind="team",
        default_duration_minutes=135,
        league_keywords=["ncaaw", "wcbb", "womens college basketball"],
    ),
    LeagueConfig(
        key="nwsl",
        name="NWSL",
        short_name="NWSL",
        sport="soccer",
        sportsdb_league_id="4521",
        sportsdb_league_name="American NWSL",
        sportsdb_sport="Soccer",
        kind="team",
        default_duration_minutes=130,
        fallback_broadcasts=["ION", "CBS", "CBSSN", "ESPN", "ESPN2", "Prime Video", "NWSL+"],
        league_keywords=["nwsl"],
    ),
    # Soccer
    LeagueConfig(
        key="epl",
        name="Premier League",
        short_name="EPL",
        sport="soccer",
        sportsdb_league_id="4328",
        sportsdb_league_name="English Premier League",
        sportsdb_sport="Soccer",
        kind="team",
        default_duration_minutes=130,
        fallback_broadcasts=[
            "USA Network",
            "NBC",
            "Peacock",
            "Sky Sports Premier League",
            "Sky Sports Main Event",
            "TNT Sports 1",
        ],
        league_keywords=["epl", "premier league", "bpl"],
    ),
    LeagueConfig(
        key="mls",
        name="MLS",
        short_name="MLS",
        sport="soccer",
        sportsdb_league_id="4346",
        sportsdb_league_name="American Major League Soccer",
        sportsdb_sport="Soccer",
        kind="team",
        default_duration_minutes=130,
        fallback_broadcasts=["MLS Season Pass", "FOX", "FS1", "Apple TV"],
        league_keywords=["mls", "mls season pass"],
    ),
    LeagueConfig(
        key="bundesliga",
        name="Bundesliga",
        short_name="Bundesliga",
        sport="soccer",
        sportsdb_league_id="4331",
        sportsdb_league_name="German Bundesliga",
        sportsdb_sport="Soccer",
        kind="team",
        default_duration_minutes=130,
        fallback_broadcasts=["ESPN+", "ESPN", "ESPN2", "ABC", "Sky Sport Bundesliga", "DAZN"],
        league_keywords=["bundesliga"],
    ),
    LeagueConfig(
        key="ucl",
        name="UEFA Champions League",
        short_name="UCL",
        sport="soccer",
        sportsdb_league_id="4480",
        sportsdb_league_name="UEFA Champions League",
        sportsdb_sport="Soccer",
        kind="team",
        default_duration_minutes=135,
        fallback_broadcasts=[
            "Paramount+",
            "CBS",
            "CBSSN",
            "TNT Sports 1",
            "TNT Sports 2",
            "TNT Sports 3",
            "DAZN",
        ],
        league_keywords=["ucl", "champions league", "uefa"],
    ),
    # Golf
    LeagueConfig(
        key="pga",
        name="PGA Tour",
        short_name="PGA",
        sport="golf",
        sportsdb_league_id="4425",
        sportsdb_league_name="PGA Tour",
        sportsdb_sport="Golf",
        kind="golf",
        default_duration_minutes=360,
        fallback_broadcasts=["Golf Channel", "CBS", "NBC", "ESPN", "ESPN+", "Sky Sports Golf"],
        league_keywords=["pga", "pga tour", "golf"],
    ),
    LeagueConfig(
        key="lpga",
        name="LPGA Tour",
        short_name="LPGA",
        sport="golf",
        sportsdb_league_id="4553",
        sportsdb_league_name="LPGA Tour",
        sportsdb_sport="Golf",
        kind="golf",
        default_duration_minutes=240,
        fallback_broadcasts=["Golf Channel", "NBC", "CBS", "ESPN+", "Sky Sports Golf"],
        league_keywords=["lpga", "golf"],
    ),
    # Motorsport
    LeagueConfig(
        key="f1",
        name="Formula 1",
        short_name="F1",
        sport="racing",
        sportsdb_league_id="4370",
        sportsdb_league_name="Formula 1",
        sportsdb_sport="Motorsport",
        kind="motorsport",
        default_duration_minutes=120,
        fallback_broadcasts=["ESPN", "ESPN2", "ABC", "ESPNU", "Sky Sports F1", "F1 TV"],
        league_keywords=["f1", "formula 1", "formula one"],
    ),
    LeagueConfig(
        key="indycar",
        name="IndyCar",
        short_name="IndyCar",
        sport="racing",
        sportsdb_league_id="4373",
        sportsdb_league_name="IndyCar Series",
        sportsdb_sport="Motorsport",
        kind="motorsport",
        default_duration_minutes=150,
        fallback_broadcasts=["FOX", "FS1", "FS2", "NBC", "USA Network", "Sky Sports F1"],
        league_keywords=["indycar", "indy car", "ntt indycar"],
    ),
    LeagueConfig(
        key="motogp",
        name="MotoGP",
        short_name="MotoGP",
        sport="racing",
        sportsdb_league_id="4407",
        sportsdb_league_name="MotoGP",
        sportsdb_sport="Motorsport",
        kind="motorsport",
        default_duration_minutes=90,
        fallback_broadcasts=[
            "MotoGP",
            "FS1",
            "FS2",
            "FOX",
            "TruTV",
            "TNT Sports 2",
            "TNT Sports 1",
            "Sky Sport MotoGP",
            "DAZN",
        ],
        league_keywords=["motogp", "moto gp"],
    ),
]

LEAGUES_BY_KEY: Dict[str, LeagueConfig] = {league.key: league for league in LEAGUES}
LEAGUES_BY_SPORTSDB_ID: Dict[str, LeagueConfig] = {
    league.sportsdb_league_id: league for league in LEAGUES if league.sportsdb_league_id
}
DEFAULT_LEAGUE_KEYS: List[str] = [league.key for league in LEAGUES]
