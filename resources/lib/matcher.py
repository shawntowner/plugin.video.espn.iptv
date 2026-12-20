"""Intelligent matcher pairing SportsDB sporting events with IPTV M3U channels."""

import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Sequence, Tuple

from .formatting import format_event_listing
from .health_checker import ChannelHealthChecker
from .leagues import LEAGUES_BY_KEY
from .models import ChannelHealth, IPTVChannel, MatchedEventChannel, SportEvent, SyncConfig


@dataclass(frozen=True)
class NetworkRule:
    """Matching rules for a single canonical sports broadcast network."""

    canonical: str
    network_names: Tuple[str, ...]
    channel_regexes: Tuple[str, ...]
    exclude_regexes: Tuple[str, ...] = ()
    preferred_region: str = ""


# Curated broadcaster rules preventing false positives (e.g., ESPN vs ESPN2, FOX vs Fox News/FS1)
BUILTIN_NETWORK_RULES: List[NetworkRule] = [
    # --- ESPN Family ---
    NetworkRule(
        canonical="ESPN",
        network_names=("espn", "espn hd", "espn usa", "espn us"),
        channel_regexes=(r"^espn(?:\s+(?:usa|us|1|network|television))?$",),
        exclude_regexes=(r"espn\s*(?:[234u]\b|\+)|\bespnews\b|espn\s*(?:plus|deportes|play|sec|acc|goal|classic)",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="ESPN2",
        network_names=("espn2", "espn 2", "espn2 usa", "espn 2 usa"),
        channel_regexes=(r"^espn\s*2(?:\s+(?:usa|us))?$",),
        exclude_regexes=(r"deportes",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="ESPNU",
        network_names=("espnu", "espn u"),
        channel_regexes=(r"^espn\s*u$",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="ESPNEWS",
        network_names=("espnews", "espn news"),
        channel_regexes=(r"^espn\s*news$|^espnews$",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="ESPN Deportes",
        network_names=("espn deportes",),
        channel_regexes=(r"\bespn\s*deportes\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="ESPN+",
        network_names=("espn+", "espn plus"),
        channel_regexes=(r"\bespn\s*(?:\+|plus)\b",),
        preferred_region="US",
    ),
    # --- Big 4 US Broadcast Networks ---
    NetworkRule(
        canonical="ABC",
        network_names=("abc", "abc usa", "abc us", "abc network"),
        channel_regexes=(
            r"^abc(?:\s+(?:network|usa|us|tv|hd|7|wabc|kabc|wls|wpvi))?$",
            r"^abc\s+\d+\b",
            r"\bwabc\b|\bkabc\b|\bwls\s*tv\b",
        ),
        exclude_regexes=(r"\babc\s*(?:news|spark|me|kids|australia|family|comedy)\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="CBS",
        network_names=("cbs", "cbs usa", "cbs us", "cbs network"),
        channel_regexes=(
            r"^cbs(?:\s+(?:network|usa|us|tv|2|wcbs|kcbs|wbbm))?$",
            r"^cbs\s+\d+\b",
            r"\bwcbs\b|\bkcbs\b",
        ),
        exclude_regexes=(r"\bcbs\s*(?:sports|news|reality|drama|justice|action|sn)\b|\bcbssn\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="NBC",
        network_names=("nbc", "nbc usa", "nbc us", "nbc network"),
        channel_regexes=(
            r"^nbc(?:\s+(?:network|usa|us|tv|4|wnbc|knbc|wmaq))?$",
            r"^nbc\s+\d+\b",
            r"\bwnbc\b|\bknbc\b",
        ),
        exclude_regexes=(r"\b(?:msnbc|cnbc|nbcsn|nbc\s*sports|nbc\s*news|nbc\s*lx|nbc\s*universo)\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="FOX",
        network_names=("fox", "fox usa", "fox us", "fox network"),
        channel_regexes=(
            r"^fox(?:\s+(?:network|usa|us|tv|5|wnyw|kttv|wfld))?$",
            r"^fox\s+\d+\b",
            r"\bwnyw\b|\bkttv\b",
        ),
        exclude_regexes=(
            r"\bfox\s*(?:sports|news|business|weather|soul|deportes|soccer|action|movies|crime|life|1|2)\b|\bfs[12]\b",
        ),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="CW",
        network_names=("cw", "the cw"),
        channel_regexes=(r"^(?:the\s+)?cw(?:\s+\d+|\s+wpix|\s+ktla)?$",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="ION",
        network_names=("ion", "ion television"),
        channel_regexes=(r"^ion(?:\s+(?:tv|television|network))?$",),
        exclude_regexes=(r"ion\s*(?:mystery|plus)",),
        preferred_region="US",
    ),
    # --- National US Cable & Sports Networks ---
    NetworkRule(
        canonical="FS1",
        network_names=("fs1", "fox sports 1", "fox sports one", "fs1 usa"),
        channel_regexes=(r"^(?:fox\s*sports\s*1|fs\s*1)$", r"\bfox\s*sports\s*1\b", r"\bfs1\b"),
        exclude_regexes=(r"\bfs\s*2\b|fox\s*sports\s*2",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="FS2",
        network_names=("fs2", "fox sports 2", "fox sports two", "fs2 usa"),
        channel_regexes=(r"^(?:fox\s*sports\s*2|fs\s*2)$", r"\bfox\s*sports\s*2\b", r"\bfs2\b"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="TNT",
        network_names=("tnt", "tnt usa", "tnt us"),
        channel_regexes=(r"^tnt(?:\s+(?:usa|us|network|drama))?$",),
        exclude_regexes=(r"\btnt\s*sports\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="TBS",
        network_names=("tbs", "tbs usa"),
        channel_regexes=(r"^tbs(?:\s+(?:usa|us|network))?$",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="truTV",
        network_names=("trutv", "tru tv", "trutv usa"),
        channel_regexes=(r"^tru\s*tv(?:\s+(?:usa|us))?$",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="USA Network",
        network_names=("usa", "usa net", "usa network"),
        channel_regexes=(r"^usa\s*network$", r"^usa\s*tv$", r"^usa$"),
        exclude_regexes=(r"usa\s*today",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="CBS Sports Network",
        network_names=("cbssn", "cbs sports network", "cbs sports net", "cbs sn", "cbs sports"),
        channel_regexes=(r"\bcbs\s*sports\s*(?:network|net)?\b", r"\bcbssn\b"),
        exclude_regexes=(r"golazo|hq",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Golf Channel",
        network_names=("golf", "golf channel", "the golf channel"),
        channel_regexes=(r"^(?:the\s+)?golf\s*channel$", r"\bgolf\s*channel\b"),
        exclude_regexes=(r"sky\s*sports\s*golf",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="NFL Network",
        network_names=("nfln", "nfl net", "nfl network"),
        channel_regexes=(r"\bnfl\s*network\b", r"^nfln$"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="NFL RedZone",
        network_names=("nfl redzone", "redzone"),
        channel_regexes=(r"\bred\s*zone\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="NBA TV",
        network_names=("nbatv", "nba tv"),
        channel_regexes=(r"\bnba\s*tv\b", r"^nbatv$"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="MLB Network",
        network_names=("mlbn", "mlb net", "mlb network"),
        channel_regexes=(r"\bmlb\s*network\b", r"^mlbn$"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="NHL Network",
        network_names=("nhln", "nhl net", "nhl network"),
        channel_regexes=(r"\bnhl\s*network\b", r"^nhln$"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="SEC Network",
        network_names=("secn", "sec network", "sec net", "secn+"),
        channel_regexes=(r"\bsec\s*network\b", r"^secn$"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="ACC Network",
        network_names=("accn", "acc network", "acc net", "accnx"),
        channel_regexes=(r"\bacc\s*network\b", r"^accn$"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Big Ten Network",
        network_names=("btn", "big ten network", "big 10 network", "b1g"),
        channel_regexes=(r"\bbig\s*(?:ten|10)\s*network\b", r"^btn$"),
        preferred_region="US",
    ),
    # --- Streaming / Pass Networks ---
    NetworkRule(
        canonical="Peacock",
        network_names=("peacock", "peacock tv", "peacock premium"),
        channel_regexes=(r"\bpeacock\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Paramount+",
        network_names=("paramount+", "paramount plus"),
        channel_regexes=(r"\bparamount\s*(?:\+|plus)\b",),
        exclude_regexes=(r"paramount\s*network",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Prime Video",
        network_names=("prime video", "amazon prime", "amazon prime video", "prime"),
        channel_regexes=(r"\b(?:amazon\s*)?prime\s*(?:video|sports|live)\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="MLS Season Pass",
        network_names=("mls season pass", "apple tv", "apple tv+"),
        channel_regexes=(r"\bmls\s*(?:season\s*pass|pass|\d+)\b", r"\bapple\s*tv\b"),
        preferred_region="US",
    ),
    # --- Major US RSNs & Canadian Sports ---
    NetworkRule(
        canonical="YES Network",
        network_names=("yes", "yes network"),
        channel_regexes=(r"^yes(?:\s+network)?$", r"\byes\s*network\b"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="NESN",
        network_names=("nesn", "nesn+", "nesn plus"),
        channel_regexes=(r"\bnesn\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="MSG",
        network_names=("msg", "msg+", "msgsn", "msg sportsnet"),
        channel_regexes=(r"^msg(?:\s*(?:\+|2|sn|sportsnet|network))?$",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="SNY",
        network_names=("sny",),
        channel_regexes=(r"^sny$", r"\bsny\s*tv\b"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="MASN",
        network_names=("masn", "masn2"),
        channel_regexes=(r"\bmasn\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Marquee Sports Network",
        network_names=("marquee", "marquee sports network", "marq"),
        channel_regexes=(r"\bmarquee\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Altitude",
        network_names=("altitude", "altitude sports", "alt"),
        channel_regexes=(r"\baltitude\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Space City Home Network",
        network_names=("space city home network", "schn", "space city"),
        channel_regexes=(r"\bspace\s*city\b", r"^schn$"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="FanDuel Sports Network",
        network_names=(
            "fanduel sports network",
            "fanduel sn",
            "bally sports",
            "fdsn",
        ),
        channel_regexes=(r"\b(?:fanduel\s*(?:sports|sn)|bally\s*sports)\b",),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="NBC Sports",
        network_names=(
            "nbcsn",
            "nbc sports",
            "nbcs boston",
            "nbcs bay area",
            "nbcs california",
            "nbcs philadelphia",
            "nbcs chicago",
            "nbc sports boston",
            "nbc sports bay area",
            "nbc sports california",
            "nbc sports philadelphia",
        ),
        channel_regexes=(r"\bnbc\s*sports\b", r"\bnbcsn\b"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="Sportsnet",
        network_names=("sportsnet", "sn", "sn1", "sno", "snw", "snp", "sne", "sportsnet one", "sportsnet 360"),
        channel_regexes=(r"\bsportsnet\b", r"^sn\s*(?:one|1|360|o|w|p|e)$"),
        preferred_region="CA",
    ),
    NetworkRule(
        canonical="TSN",
        network_names=("tsn", "tsn1", "tsn2", "tsn3", "tsn4", "tsn5", "tsn+"),
        channel_regexes=(r"\btsn\s*[1-5]?\b",),
        preferred_region="CA",
    ),
    # --- International / UK / Soccer / Motorsport Networks ---
    NetworkRule(
        canonical="Sky Sports Premier League",
        network_names=("sky sports premier league", "sky sports pl", "sky sports football"),
        channel_regexes=(r"\bsky\s*sports?\s*(?:premier\s*league|pl|football)\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="Sky Sports Main Event",
        network_names=("sky sports main event", "sky sports"),
        channel_regexes=(r"\bsky\s*sports?\s*main\s*event\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="Sky Sports F1",
        network_names=("sky sports f1", "sky sport f1"),
        channel_regexes=(r"\bsky\s*sports?\s*f1\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="Sky Sports Golf",
        network_names=("sky sports golf",),
        channel_regexes=(r"\bsky\s*sports?\s*golf\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="Sky Sport Bundesliga",
        network_names=("sky sport bundesliga", "sky bundesliga"),
        channel_regexes=(r"\bsky\s*sports?\s*bundesliga\b",),
        preferred_region="DE",
    ),
    NetworkRule(
        canonical="Sky Sport MotoGP",
        network_names=("sky sport motogp", "sky sports motogp"),
        channel_regexes=(r"\bsky\s*sports?\s*moto\s*gp\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="TNT Sports 1",
        network_names=("tnt sports 1", "tnt sports", "tnt sports 1 uk", "bt sport 1"),
        channel_regexes=(r"\b(?:tnt\s*sports?|bt\s*sports?)\s*1\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="TNT Sports 2",
        network_names=("tnt sports 2", "tnt sports 2 uk", "bt sport 2"),
        channel_regexes=(r"\b(?:tnt\s*sports?|bt\s*sports?)\s*2\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="TNT Sports 3",
        network_names=("tnt sports 3", "tnt sports 3 uk", "bt sport 3"),
        channel_regexes=(r"\b(?:tnt\s*sports?|bt\s*sports?)\s*3\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="TNT Sports 4",
        network_names=("tnt sports 4", "tnt sports 4 uk", "bt sport 4"),
        channel_regexes=(r"\b(?:tnt\s*sports?|bt\s*sports?)\s*4\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="F1 TV",
        network_names=("f1 tv", "f1tv", "f1 tv pro"),
        channel_regexes=(r"\bf1\s*tv\b", r"\bformula\s*1\b"),
        preferred_region="US",
    ),
    NetworkRule(
        canonical="MotoGP",
        network_names=("motogp", "moto gp", "motogp videopass"),
        channel_regexes=(r"\bmoto\s*gp\b",),
        preferred_region="UK",
    ),
    NetworkRule(
        canonical="DAZN",
        network_names=("dazn", "dazn usa", "dazn uk", "dazn canada", "dazn de"),
        channel_regexes=(r"\bdazn\b",),
    ),
    NetworkRule(
        canonical="beIN Sports",
        network_names=("bein sports", "bein", "bein sports usa"),
        channel_regexes=(r"\bbein\s*sports?\b",),
    ),
]


STARTER_ALIASES_TEMPLATE: Dict[str, List[str]] = {
    "_comment": [
        "Map SportsDB broadcast names (keys) to custom IPTV channel name substrings (values).",
        "Example: 'FanDuel SN SoCal': ['Bally Sports SoCal', 'FanDuel SoCal']",
    ],
    "ESPN": ["ESPN"],
    "ESPN2": ["ESPN2", "ESPN 2"],
    "FS1": ["FS1", "Fox Sports 1"],
    "USA Network": ["USA Network"],
    "MotoGP": ["MotoGP", "TNT Sports 2", "FS1"],
}


def load_custom_aliases(addon_data_dir: str) -> Dict[str, List[str]]:
    """Load user-editable broadcaster alias overrides from addon_data/aliases.json."""
    if not addon_data_dir:
        return {}
    path = os.path.join(addon_data_dir, "aliases.json")
    if not os.path.isfile(path):
        try:
            os.makedirs(addon_data_dir, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(STARTER_ALIASES_TEMPLATE, f, indent=2)
        except OSError:
            pass
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return {}
        cleaned: Dict[str, List[str]] = {}
        for k, v in data.items():
            if k.startswith("_"):
                continue
            if isinstance(v, list):
                cleaned[k.strip().lower()] = [str(x).strip() for x in v if str(x).strip()]
            elif isinstance(v, str) and v.strip():
                cleaned[k.strip().lower()] = [v.strip()]
        return cleaned
    except (OSError, ValueError):
        return {}


_TEAM_STOPWORDS = {
    "fc",
    "sc",
    "cf",
    "ac",
    "afc",
    "sv",
    "vfb",
    "vfl",
    "rb",
    "tsg",
    "fsv",
    "united",
    "city",
    "state",
    "st",
    "the",
    "at",
    "vs",
    "de",
    "la",
    "new",
    "san",
    "los",
    "real",
    "sporting",
    "inter",
    "club",
    "athletic",
}


def _team_match_tokens(full_name: str, short_name: str, abbr: str) -> List[str]:
    """Build distinctive search terms for a team (e.g. 'Los Angeles Lakers' -> ['los angeles lakers', 'lakers'])."""
    tokens: List[str] = []
    for candidate in (full_name, short_name):
        c = re.sub(r"[^a-z0-9\s]", " ", (candidate or "").lower())
        c = re.sub(r"\s+", " ", c).strip()
        if len(c) >= 3 and c not in tokens:
            tokens.append(c)

    # Also take the last distinctive word (mascot/nickname like 'lakers', 'celtics', 'arsenal', 'bayern')
    for candidate in (short_name, full_name):
        words = [
            w
            for w in re.sub(r"[^a-z0-9\s]", " ", (candidate or "").lower()).split()
            if len(w) >= 4 and w not in _TEAM_STOPWORDS
        ]
        if words:
            mascot = words[-1]
            if mascot not in tokens:
                tokens.append(mascot)
            first = words[0]
            if first not in tokens and len(first) >= 5:
                tokens.append(first)

    return tokens


def _word_boundary_in(term: str, haystack: str) -> bool:
    if not term or not haystack:
        return False
    return re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", haystack) is not None


class EventMatcher:
    """Matches SportEvents against a list of IPTVChannels."""

    def __init__(
        self,
        channels: Sequence[IPTVChannel],
        config: SyncConfig,
        custom_aliases: Optional[Dict[str, List[str]]] = None,
    ) -> None:
        self.channels = list(channels)
        self.config = config
        self.custom_aliases = custom_aliases or {}
        self._preferred_regions = [
            r.strip().upper() for r in (config.preferred_regions or []) if r.strip()
        ]

        # Precompile builtin rules and lookup map
        self._network_to_rule: Dict[str, NetworkRule] = {}
        self._compiled_rules: Dict[
            str, Tuple[List[re.Pattern], List[re.Pattern], NetworkRule]
        ] = {}
        for rule in BUILTIN_NETWORK_RULES:
            inc_pats = [re.compile(p, re.IGNORECASE) for p in rule.channel_regexes]
            exc_pats = [re.compile(p, re.IGNORECASE) for p in rule.exclude_regexes]
            self._compiled_rules[rule.canonical] = (inc_pats, exc_pats, rule)
            for alias in rule.network_names:
                self._network_to_rule[alias.lower()] = rule

        # Precompute channel search text once for speed on large playlists
        self._channel_index: List[Tuple[IPTVChannel, str, str, str]] = []
        for ch in self.channels:
            clean_l = (ch.clean_name or ch.name).lower()
            raw_l = re.sub(r"[^a-z0-9\+\s]", " ", (ch.name or "").lower())
            raw_l = re.sub(r"\s+", " ", raw_l).strip()
            group_l = (ch.group_title or "").lower()
            self._channel_index.append((ch, clean_l, raw_l, group_l))

    def _region_bonus(self, ch: IPTVChannel, rule_region: str = "") -> float:
        bonus = 0.0
        ch_reg = (ch.region_tag or "").upper()
        if ch_reg and self._preferred_regions:
            if ch_reg in self._preferred_regions:
                idx = self._preferred_regions.index(ch_reg)
                bonus += max(1.0, 10.0 - idx * 3.0)
            else:
                bonus -= 4.0
        if rule_region and ch_reg == rule_region.upper():
            bonus += 3.0
        return bonus

    def _find_direct_event_matches(
        self, event: SportEvent
    ) -> List[Tuple[float, IPTVChannel, str, str]]:
        """Find dedicated event/PPV/League Pass channels mentioning the actual matchup or GP."""
        matches: List[Tuple[float, IPTVChannel, str, str]] = []
        league_cfg = LEAGUES_BY_KEY.get(event.league_key)
        league_kws = league_cfg.league_keywords if league_cfg else [event.league_key]

        # 1. Team matchup channels (both teams in channel title)
        if event.home_team and event.away_team:
            home_tokens = _team_match_tokens(event.home_team, event.home_short, event.home_abbr)
            away_tokens = _team_match_tokens(event.away_team, event.away_short, event.away_abbr)

            for ch, clean_l, raw_l, group_l in self._channel_index:
                home_hit = any(_word_boundary_in(t, raw_l) for t in home_tokens)
                away_hit = any(_word_boundary_in(t, raw_l) for t in away_tokens)

                if home_hit and away_hit:
                    score = 135.0 if self.config.prefer_direct_event_channels else 88.0
                    score += ch.quality_score * 0.5 + self._region_bonus(ch)
                    if any(kw in group_l or kw in raw_l for kw in league_kws):
                        score += 6.0
                    matches.append((score, ch, "Direct Event Feed", "direct_matchup"))
                    continue

                # Single team dedicated channel (e.g. "NBA League Pass: Boston Celtics" in NBA group)
                if (home_hit or away_hit) and any(
                    kw in group_l or kw in raw_l for kw in league_kws
                ):
                    # Avoid matching a channel that is clearly a matchup with a different opponent
                    if re.search(r"\b(?:vs\.?|v\.?|@|at)\b", raw_l):
                        continue
                    score = 72.0 + ch.quality_score * 0.4 + self._region_bonus(ch)
                    team_label = event.home_short if home_hit else event.away_short
                    matches.append((score, ch, f"{event.league_name} ({team_label})", "team_channel"))

        # 2. Motorsport / Golf dedicated event channels (e.g. "F1 Live: Abu Dhabi GP", "MotoGP Live")
        elif event.sport in ("racing", "golf"):
            # Extract distinctive words from tournament / GP name
            base_name = event.name.split(" - ")[0]
            sig_words = [
                w
                for w in re.sub(r"[^a-z0-9\s]", " ", base_name.lower()).split()
                if len(w) >= 4
                and w
                not in {
                    "grand",
                    "prix",
                    "open",
                    "championship",
                    "classic",
                    "invitational",
                    "tour",
                    "round",
                    "race",
                    "sprint",
                    "practice",
                    "qualifying",
                }
            ]
            for ch, clean_l, raw_l, group_l in self._channel_index:
                has_league_kw = any(
                    _word_boundary_in(kw, raw_l) or kw in group_l for kw in league_kws
                )
                if not has_league_kw:
                    continue
                if sig_words and any(_word_boundary_in(w, raw_l) for w in sig_words):
                    score = 130.0 if self.config.prefer_direct_event_channels else 85.0
                    score += ch.quality_score * 0.5 + self._region_bonus(ch)
                    matches.append((score, ch, f"{event.league_name} Event Feed", "direct_event"))

        return matches

    def _match_broadcast_name(
        self, broadcast_name: str, market_priority: int
    ) -> List[Tuple[float, IPTVChannel, str, str]]:
        """Match a single broadcast network string against indexed IPTV channels."""
        results: List[Tuple[float, IPTVChannel, str, str]] = []
        b_raw = broadcast_name.strip()
        b_lower = b_raw.lower()
        if not b_lower:
            return results

        # Priority bonus: national(0) > home(1) > away(2) > international(3) > fallback(4)
        market_bonus = max(0.0, 16.0 - market_priority * 4.0)

        # 1. Check user custom alias overrides first
        if b_lower in self.custom_aliases:
            targets = [t.lower() for t in self.custom_aliases[b_lower]]
            for ch, clean_l, raw_l, _group_l in self._channel_index:
                for target in targets:
                    if clean_l == target or _word_boundary_in(target, clean_l):
                        score = 98.0 + market_bonus + ch.quality_score * 0.5 + self._region_bonus(ch)
                        results.append((score, ch, b_raw, "custom_alias"))
                        break
            if results:
                return results

        # 2. Check builtin curated network rules
        rule = self._network_to_rule.get(b_lower)
        if rule is None:
            # Handle regional network variants like "FanDuel SN Southeast" or "NBC Sports Bay Area"
            for alias_key, candidate_rule in self._network_to_rule.items():
                if len(alias_key) >= 6 and alias_key in b_lower:
                    rule = candidate_rule
                    break

        if rule is not None:
            inc_pats, exc_pats, _ = self._compiled_rules[rule.canonical]
            for ch, clean_l, raw_l, _group_l in self._channel_index:
                if any(ep.search(clean_l) or ep.search(raw_l) for ep in exc_pats):
                    continue
                matched = False
                exact_bonus = 0.0
                for idx, pat in enumerate(inc_pats):
                    if pat.search(clean_l):
                        matched = True
                        if idx == 0:
                            exact_bonus = 6.0
                        break
                if matched:
                    score = (
                        85.0
                        + exact_bonus
                        + market_bonus
                        + ch.quality_score * 0.5
                        + self._region_bonus(ch, rule.preferred_region)
                    )
                    # Slightly penalize generic RSN match if broadcast specified a sub-region
                    if rule.canonical in ("FanDuel Sports Network", "NBC Sports", "Sportsnet"):
                        sub_tokens = [
                            w
                            for w in b_lower.split()
                            if len(w) >= 4
                            and w
                            not in {
                                "fanduel",
                                "bally",
                                "sports",
                                "network",
                                "sportsnet",
                                "nbcs",
                            }
                        ]
                        if sub_tokens and any(_word_boundary_in(t, raw_l) for t in sub_tokens):
                            score += 10.0
                    results.append((score, ch, rule.canonical, f"network_rule:{rule.canonical}"))
            return results

        # 3. Generic exact / word-boundary fallback for unmapped networks (e.g. local RSNs)
        norm_b = re.sub(r"[^a-z0-9\+\s]", " ", b_lower)
        norm_b = re.sub(r"\s+", " ", norm_b).strip()
        if len(norm_b) < 3:
            return results

        for ch, clean_l, _raw_l, _group_l in self._channel_index:
            if clean_l == norm_b:
                score = 84.0 + market_bonus + ch.quality_score * 0.5 + self._region_bonus(ch)
                results.append((score, ch, b_raw, "exact_name"))
            elif len(norm_b) >= 4 and _word_boundary_in(norm_b, clean_l):
                score = 74.0 + market_bonus + ch.quality_score * 0.5 + self._region_bonus(ch)
                results.append((score, ch, b_raw, "partial_name"))

        return results

    def match_event(self, event: SportEvent) -> List[Tuple[float, IPTVChannel, str, str]]:
        """Return ranked candidate IPTV channels for a single SportEvent."""
        candidates: List[Tuple[float, IPTVChannel, str, str]] = []
        candidates.extend(self._find_direct_event_matches(event))

        for broadcast in sorted(event.broadcasts, key=lambda b: b.priority):
            candidates.extend(self._match_broadcast_name(broadcast.name, broadcast.priority))

        # Deduplicate by stream URL, keeping highest score per unique stream
        best_by_url: Dict[str, Tuple[float, IPTVChannel, str, str]] = {}
        for item in candidates:
            score, ch, _bname, _reason = item
            existing = best_by_url.get(ch.url)
            if existing is None or score > existing[0]:
                best_by_url[ch.url] = item

        ranked = sorted(
            best_by_url.values(),
            key=lambda x: (-x[0], -x[1].quality_score, x[1].name.lower()),
        )
        return ranked

    def _format_channel_name(
        self, event: SportEvent, broadcast_label: str, feed_index: int
    ) -> str:
        fmt = self.config.channel_name_format
        if fmt == 0:
            base = format_event_listing(
                home_team=event.home_team,
                away_team=event.away_team,
                league_key=event.league_key,
                event_name=event.name or event.short_name or f"{event.league_name} Event",
                start_utc=event.start_utc,
                venue=event.venue,
                tz_name=self.config.display_timezone,
            )
        else:
            matchup = event.short_name or event.name
            if fmt == 2:
                base = f"{matchup} ({broadcast_label})" if broadcast_label else matchup
            elif fmt == 3:
                base = f"{event.league_name}: {matchup}"
            else:
                base = (
                    f"{event.league_name}: {matchup} ({broadcast_label})"
                    if broadcast_label
                    else f"{event.league_name}: {matchup}"
                )
        if feed_index > 1:
            base = f"{base} [Feed {feed_index}]"
        return base

    def _group_names(self, event: SportEvent) -> List[str]:
        """Return the groups for an event in the selected channel layout."""
        league_name = (event.league_name or event.league_key or "Sports").strip()
        if self.config.group_mode == 0:
            return ["Live Sports"]
        if self.config.group_mode == 1:
            # Preserve the original prefixed league-group names for existing
            # playlists, while also including the combined Live Sports group.
            league_group = f"Live Sports - {league_name}"
        else:
            league_group = league_name
        if league_group == "Live Sports":
            return ["Live Sports"]
        return ["Live Sports", league_group]

    def _group_name(self, event: SportEvent) -> str:
        """Return the primary group for the original single-group field."""
        return self._group_names(event)[-1]

    def match_all(
        self,
        events: Sequence[SportEvent],
        now_utc: Optional[datetime] = None,
        health_checker: Optional[ChannelHealthChecker] = None,
    ) -> Tuple[List[MatchedEventChannel], List[SportEvent]]:
        """Match all active/scheduled events to IPTV channels and assign PVR channel numbers."""
        now = now_utc or datetime.now(timezone.utc)
        retention_minutes = max(0, self.config.finished_event_retention_minutes)
        finished_cutoff = now - timedelta(minutes=retention_minutes)

        matched: List[MatchedEventChannel] = []
        unmatched: List[SportEvent] = []
        chno = max(1, self.config.channel_start_number)
        max_feeds = max(1, self.config.max_feeds_per_event)
        max_probe_candidates = max(max_feeds, max(1, self.config.health_check_max_candidates))

        ranked_events: List[Tuple[SportEvent, List[Tuple[float, IPTVChannel, str, str]]]] = []
        for event in events:
            # Remove every event once its end + retention window has passed,
            # regardless of whether the API has updated its status to final.
            if event.end_utc <= finished_cutoff:
                continue

            ranked = self.match_event(event)
            if not ranked:
                unmatched.append(event)
                continue
            ranked_events.append((event, ranked))

        # Pre-probe unique top candidate streams across all events in a single bounded batch
        if health_checker is not None and ranked_events:
            channels_to_probe: List[IPTVChannel] = []
            for _event, ranked in ranked_events:
                for _score, ch, _b_label, _reason in ranked[:max_probe_candidates]:
                    channels_to_probe.append(ch)
            health_checker.probe_channels(channels_to_probe)

        for event, ranked in ranked_events:
            selected_entries: List[
                Tuple[float, IPTVChannel, str, str, Optional[ChannelHealth], str]
            ] = []

            if health_checker is not None:
                checked = health_checker.select_best_candidates(
                    ranked,
                    max_feeds=max_feeds,
                    max_candidates=max_probe_candidates,
                    skip_unhealthy=self.config.health_check_skip_unhealthy,
                )
                if not checked:
                    unmatched.append(event)
                    continue
                selected_entries = [
                    (score, ch, b_label, reason, health, note)
                    for score, ch, b_label, reason, health, note in checked
                ]
            else:
                for score, ch, b_label, reason in ranked[:max_feeds]:
                    selected_entries.append((score, ch, b_label, reason, None, ""))

            for feed_idx, (score, ch, b_label, reason, health, note) in enumerate(
                selected_entries, start=1
            ):
                suffix = f"_f{feed_idx}" if feed_idx > 1 else ""
                channel_id = f"sportsdb.iptv.{event.event_id}{suffix}"
                display_name = self._format_channel_name(event, b_label, feed_idx)
                matched.append(
                    MatchedEventChannel(
                        channel_id=channel_id,
                        channel_number=chno,
                        display_name=display_name,
                        group_name=self._group_name(event),
                        group_names=self._group_names(event),
                        event=event,
                        iptv_channel=ch,
                        matched_broadcast=b_label,
                        match_score=round(score, 2),
                        match_reason=reason,
                        feed_index=feed_idx,
                        health=health,
                        health_note=note,
                    )
                )
                chno += 1

        return matched, unmatched
