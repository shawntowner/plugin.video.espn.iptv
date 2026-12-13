"""Supported sports and leagues registry for ESPN and MotoGP schedule APIs."""

from dataclasses import dataclass, field
from typing import Dict, List


@dataclass(frozen=True)
class LeagueConfig:
    """Metadata and API details for a single league."""

    key: str
    name: str
    short_name: str
    sport: str
    espn_slug: str = ""
    source: str = "espn"  # "espn" or "motogp_pulselive"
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
        espn_slug="football/nfl",
        kind="team",
        default_duration_minutes=210,
        league_keywords=["nfl", "nfl sunday ticket", "sunday ticket"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/nfl.png",
    ),
    LeagueConfig(
        key="nba",
        name="NBA",
        short_name="NBA",
        sport="basketball",
        espn_slug="basketball/nba",
        kind="team",
        default_duration_minutes=165,
        league_keywords=["nba", "nba league pass", "league pass"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/nba.png",
    ),
    LeagueConfig(
        key="wnba",
        name="WNBA",
        short_name="WNBA",
        sport="basketball",
        espn_slug="basketball/wnba",
        kind="team",
        default_duration_minutes=135,
        league_keywords=["wnba", "wnba league pass"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/wnba.png",
    ),
    LeagueConfig(
        key="mlb",
        name="MLB",
        short_name="MLB",
        sport="baseball",
        espn_slug="baseball/mlb",
        kind="team",
        default_duration_minutes=195,
        league_keywords=["mlb", "mlb.tv", "mlb extra innings"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/mlb.png",
    ),
    LeagueConfig(
        key="nhl",
        name="NHL",
        short_name="NHL",
        sport="hockey",
        espn_slug="hockey/nhl",
        kind="team",
        default_duration_minutes=165,
        league_keywords=["nhl", "nhl center ice", "espn+"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/nhl.png",
    ),
    LeagueConfig(
        key="ncaaf",
        name="NCAA Football",
        short_name="NCAAF",
        sport="football",
        espn_slug="football/college-football",
        kind="team",
        default_duration_minutes=210,
        league_keywords=["ncaaf", "cfb", "college football"],
        logo_url="https://a.espncdn.com/i/teamlogos/ncaa/500/ncaa.png",
    ),
    LeagueConfig(
        key="ncaab",
        name="NCAA Men's Basketball",
        short_name="NCAAB",
        sport="basketball",
        espn_slug="basketball/mens-college-basketball",
        kind="team",
        default_duration_minutes=135,
        league_keywords=["ncaab", "ncaam", "cbb", "college basketball"],
        logo_url="https://a.espncdn.com/i/teamlogos/ncaa/500/ncaa.png",
    ),
    LeagueConfig(
        key="ncaaw",
        name="NCAA Women's Basketball",
        short_name="NCAAW",
        sport="basketball",
        espn_slug="basketball/womens-college-basketball",
        kind="team",
        default_duration_minutes=135,
        league_keywords=["ncaaw", "wcbb", "womens college basketball"],
        logo_url="https://a.espncdn.com/i/teamlogos/ncaa/500/ncaa.png",
    ),
    LeagueConfig(
        key="nwsl",
        name="NWSL",
        short_name="NWSL",
        sport="soccer",
        espn_slug="soccer/usa.nwsl",
        kind="team",
        default_duration_minutes=130,
        fallback_broadcasts=["ION", "CBS", "CBSSN", "ESPN", "ESPN2", "Prime Video", "NWSL+"],
        league_keywords=["nwsl"],
        logo_url="https://a.espncdn.com/i/leaguelogos/soccer/500/2323.png",
    ),
    # Soccer
    LeagueConfig(
        key="epl",
        name="Premier League",
        short_name="EPL",
        sport="soccer",
        espn_slug="soccer/eng.1",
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
        logo_url="https://a.espncdn.com/i/leaguelogos/soccer/500/23.png",
    ),
    LeagueConfig(
        key="mls",
        name="MLS",
        short_name="MLS",
        sport="soccer",
        espn_slug="soccer/usa.1",
        kind="team",
        default_duration_minutes=130,
        fallback_broadcasts=["MLS Season Pass", "FOX", "FS1", "Apple TV"],
        league_keywords=["mls", "mls season pass"],
        logo_url="https://a.espncdn.com/i/leaguelogos/soccer/500/19.png",
    ),
    LeagueConfig(
        key="bundesliga",
        name="Bundesliga",
        short_name="Bundesliga",
        sport="soccer",
        espn_slug="soccer/ger.1",
        kind="team",
        default_duration_minutes=130,
        fallback_broadcasts=["ESPN+", "ESPN", "ESPN2", "ABC", "Sky Sport Bundesliga", "DAZN"],
        league_keywords=["bundesliga"],
        logo_url="https://a.espncdn.com/i/leaguelogos/soccer/500/10.png",
    ),
    LeagueConfig(
        key="ucl",
        name="UEFA Champions League",
        short_name="UCL",
        sport="soccer",
        espn_slug="soccer/uefa.champions",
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
        logo_url="https://a.espncdn.com/i/leaguelogos/soccer/500/2.png",
    ),
    # Golf
    LeagueConfig(
        key="pga",
        name="PGA Tour",
        short_name="PGA",
        sport="golf",
        espn_slug="golf/pga",
        kind="golf",
        default_duration_minutes=360,
        fallback_broadcasts=["Golf Channel", "CBS", "NBC", "ESPN", "ESPN+", "Sky Sports Golf"],
        league_keywords=["pga", "pga tour", "golf"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/pga.png",
    ),
    LeagueConfig(
        key="lpga",
        name="LPGA Tour",
        short_name="LPGA",
        sport="golf",
        espn_slug="golf/lpga",
        kind="golf",
        default_duration_minutes=240,
        fallback_broadcasts=["Golf Channel", "NBC", "CBS", "ESPN+", "Sky Sports Golf"],
        league_keywords=["lpga", "golf"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/lpga.png",
    ),
    # Motorsport
    LeagueConfig(
        key="f1",
        name="Formula 1",
        short_name="F1",
        sport="racing",
        espn_slug="racing/f1",
        kind="motorsport",
        default_duration_minutes=120,
        fallback_broadcasts=["ESPN", "ESPN2", "ABC", "ESPNU", "Sky Sports F1", "F1 TV"],
        league_keywords=["f1", "formula 1", "formula one"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/f1.png",
    ),
    LeagueConfig(
        key="indycar",
        name="IndyCar",
        short_name="IndyCar",
        sport="racing",
        espn_slug="racing/irl",
        kind="motorsport",
        default_duration_minutes=150,
        fallback_broadcasts=["FOX", "FS1", "FS2", "NBC", "USA Network", "Sky Sports F1"],
        league_keywords=["indycar", "indy car", "ntt indycar"],
        logo_url="https://a.espncdn.com/i/teamlogos/leagues/500/irl.png",
    ),
    LeagueConfig(
        key="motogp",
        name="MotoGP",
        short_name="MotoGP",
        sport="racing",
        espn_slug="",
        source="motogp_pulselive",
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
        logo_url="https://resources.motogp.pulselive.com/photo-resources/2023/03/23/motogp-logo.png",
    ),
]

LEAGUES_BY_KEY: Dict[str, LeagueConfig] = {league.key: league for league in LEAGUES}
DEFAULT_LEAGUE_KEYS: List[str] = [league.key for league in LEAGUES]
