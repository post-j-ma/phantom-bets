import logging
import os
import random
import time
from datetime import datetime, timedelta

import requests as http_requests
from sqlalchemy.orm import Session

from models import Bet, Game, Parlay, ParlayLeg

logger = logging.getLogger(__name__)

API_KEY = os.environ.get("ODDS_API_KEY", "")
BASE_URL = "https://api.the-odds-api.com/v4"
CACHE_TTL = 600
SCORE_CACHE_TTL = 300

SPORT_KEYS = {
    "NFL": "americanfootball_nfl",
    "NBA": "basketball_nba",
    "NHL": "icehockey_nhl",
    "MLB": "baseball_mlb",
}

_cache = {}


def _get_cached(key):
    if key in _cache:
        data, expires = _cache[key]
        if time.time() < expires:
            return data
        del _cache[key]
    return None


def _set_cached(key, data, ttl=CACHE_TTL):
    _cache[key] = (data, time.time() + ttl)


def _decimal_to_american(dec):
    if dec >= 2.0:
        return round((dec - 1) * 100)
    return round(-100 / (dec - 1))


def american_to_decimal(amer):
    if amer > 0:
        return 1 + (amer / 100)
    return 1 + (100 / abs(amer))


def _fetch_odds_api(sport_key):
    if not API_KEY:
        return None
    try:
        resp = http_requests.get(
            f"{BASE_URL}/sports/{sport_key}/odds",
            params={
                "apiKey": API_KEY,
                "regions": "us",
                "markets": "h2h,spreads,totals",
                "oddsFormat": "decimal",
            },
            headers={"User-Agent": "phantom-bets-app (no contact)"},
            timeout=10,
        )
        if resp.status_code == 200:
            remaining = resp.headers.get("x-requests-remaining", "?")
            logger.info("Odds API: %s requests remaining", remaining)
            return resp.json()
        logger.warning("Odds API %d for %s", resp.status_code, sport_key)
    except Exception as e:
        logger.warning("Odds API error for %s: %s", sport_key, e)
    return None


def _fetch_scores_api(sport_key):
    if not API_KEY:
        return None
    try:
        resp = http_requests.get(
            f"{BASE_URL}/sports/{sport_key}/scores",
            params={"apiKey": API_KEY, "daysFrom": 1},
            headers={"User-Agent": "phantom-bets-app (no contact)"},
            timeout=10,
        )
        if resp.status_code == 200:
            return resp.json()
    except Exception as e:
        logger.warning("Scores API error for %s: %s", sport_key, e)
    return None


def _parse_api_game(event, sport):
    bookmaker = next(iter(event.get("bookmakers", [])), None)
    if not bookmaker:
        return None

    markets = {m["key"]: m for m in bookmaker.get("markets", [])}
    home = event["home_team"]
    away = event["away_team"]

    h2h = markets.get("h2h", {}).get("outcomes", [])
    spreads_data = markets.get("spreads", {}).get("outcomes", [])
    totals_data = markets.get("totals", {}).get("outcomes", [])

    home_ml, away_ml = -110, -110
    for o in h2h:
        if o["name"] == home:
            home_ml = _decimal_to_american(o["price"])
        elif o["name"] == away:
            away_ml = _decimal_to_american(o["price"])

    spread_home, spread_away = -1.5, 1.5
    spread_home_odds, spread_away_odds = -110, -110
    for o in spreads_data:
        if o["name"] == home:
            spread_home = o.get("point", -1.5)
            spread_home_odds = _decimal_to_american(o["price"])
        elif o["name"] == away:
            spread_away = o.get("point", 1.5)
            spread_away_odds = _decimal_to_american(o["price"])

    total_line = TOTAL_RANGES.get(sport, (38.5, 54.5))[0]
    over_odds, under_odds = -110, -110
    for o in totals_data:
        if o["name"] == "Over":
            total_line = o.get("point", total_line)
            over_odds = _decimal_to_american(o["price"])
        elif o["name"] == "Under":
            under_odds = _decimal_to_american(o["price"])

    ct = event["commence_time"]
    if ct.endswith("Z"):
        ct = ct[:-1] + "+00:00"
    commence = datetime.fromisoformat(ct).replace(tzinfo=None)

    return dict(
        api_id=event["id"],
        sport=sport,
        home_team=home,
        away_team=away,
        commence_time=commence,
        home_ml=home_ml,
        away_ml=away_ml,
        spread_home=spread_home,
        spread_away=spread_away,
        spread_home_odds=spread_home_odds,
        spread_away_odds=spread_away_odds,
        total_line=total_line,
        over_odds=over_odds,
        under_odds=under_odds,
    )


# ---------------------------------------------------------------------------
# Mock data fallback
# ---------------------------------------------------------------------------

TEAMS = {
    "NFL": [
        ("Kansas City Chiefs", "KC"), ("Buffalo Bills", "BUF"),
        ("Philadelphia Eagles", "PHI"), ("San Francisco 49ers", "SF"),
        ("Dallas Cowboys", "DAL"), ("Miami Dolphins", "MIA"),
        ("Baltimore Ravens", "BAL"), ("Detroit Lions", "DET"),
        ("Cincinnati Bengals", "CIN"), ("Jacksonville Jaguars", "JAX"),
        ("New York Jets", "NYJ"), ("Minnesota Vikings", "MIN"),
        ("Green Bay Packers", "GB"), ("Los Angeles Rams", "LAR"),
        ("Seattle Seahawks", "SEA"), ("Cleveland Browns", "CLE"),
    ],
    "NBA": [
        ("Boston Celtics", "BOS"), ("Denver Nuggets", "DEN"),
        ("Milwaukee Bucks", "MIL"), ("Phoenix Suns", "PHX"),
        ("Los Angeles Lakers", "LAL"), ("Golden State Warriors", "GSW"),
        ("Philadelphia 76ers", "PHI"), ("Miami Heat", "MIA"),
        ("New York Knicks", "NYK"), ("Dallas Mavericks", "DAL"),
        ("Sacramento Kings", "SAC"), ("Cleveland Cavaliers", "CLE"),
        ("Memphis Grizzlies", "MEM"), ("Oklahoma City Thunder", "OKC"),
    ],
    "NHL": [
        ("Edmonton Oilers", "EDM"), ("Florida Panthers", "FLA"),
        ("Dallas Stars", "DAL"), ("Colorado Avalanche", "COL"),
        ("New York Rangers", "NYR"), ("Carolina Hurricanes", "CAR"),
        ("Boston Bruins", "BOS"), ("Toronto Maple Leafs", "TOR"),
        ("Vegas Golden Knights", "VGK"), ("Tampa Bay Lightning", "TBL"),
        ("Winnipeg Jets", "WPG"), ("Vancouver Canucks", "VAN"),
    ],
    "MLB": [
        ("Los Angeles Dodgers", "LAD"), ("Atlanta Braves", "ATL"),
        ("Houston Astros", "HOU"), ("Texas Rangers", "TEX"),
        ("Baltimore Orioles", "BAL"), ("Tampa Bay Rays", "TB"),
        ("Philadelphia Phillies", "PHI"), ("Arizona Diamondbacks", "AZ"),
        ("Minnesota Twins", "MIN"), ("Milwaukee Brewers", "MIL"),
        ("New York Yankees", "NYY"), ("San Diego Padres", "SD"),
    ],
}

SCORE_RANGES = {
    "NFL": (10, 42),
    "NBA": (88, 135),
    "NHL": (0, 6),
    "MLB": (0, 12),
}

TOTAL_RANGES = {
    "NFL": (38.5, 54.5),
    "NBA": (210.5, 240.5),
    "NHL": (5.5, 7.5),
    "MLB": (7.5, 10.5),
}

SPREAD_RANGES = {
    "NFL": (1.5, 10.5),
    "NBA": (1.5, 12.5),
    "NHL": (1.5, 2.5),
    "MLB": (1.5, 2.5),
}


def _generate_odds():
    fav = random.randint(-280, -110)
    if fav >= -150:
        dog = random.randint(100, 160)
    elif fav >= -200:
        dog = random.randint(130, 220)
    else:
        dog = random.randint(180, 300)
    return fav, dog


def _generate_spread(sport):
    lo, hi = SPREAD_RANGES[sport]
    return round(random.uniform(lo, hi) * 2) / 2


def _seed_mock_games(db: Session, count_per_sport: int = 8):
    now = datetime.utcnow()
    for sport, teams in TEAMS.items():
        shuffled = list(teams)
        random.shuffle(shuffled)
        pairs = [(shuffled[i], shuffled[i + 1]) for i in range(0, min(len(shuffled), count_per_sport * 2), 2)]

        for home, away in pairs:
            hours_ahead = random.uniform(1, 72)
            commence = now + timedelta(hours=hours_ahead)
            home_fav = random.random() < 0.5
            fav_ml, dog_ml = _generate_odds()

            if home_fav:
                h_ml, a_ml = fav_ml, dog_ml
                spread = _generate_spread(sport)
            else:
                h_ml, a_ml = dog_ml, fav_ml
                spread = -_generate_spread(sport)

            lo, hi = TOTAL_RANGES[sport]
            total = round(random.uniform(lo, hi) * 2) / 2

            sp_h_odds = random.choice([-110, -115, -105])
            sp_a_odds = random.choice([-110, -105, -115])
            ov_odds = random.choice([-110, -115, -105])
            un_odds = random.choice([-110, -105, -115])

            game = Game(
                sport=sport,
                home_team=home[0],
                away_team=away[0],
                commence_time=commence,
                home_ml=h_ml,
                away_ml=a_ml,
                spread_home=round(-spread, 1),
                spread_away=round(spread, 1),
                total_line=total,
                spread_home_odds=sp_h_odds,
                spread_away_odds=sp_a_odds,
                over_odds=ov_odds,
                under_odds=un_odds,
            )
            db.add(game)
    db.commit()


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def seed_games(db: Session, count_per_sport: int = 8):
    existing = db.query(Game).filter(Game.status == "upcoming").count()
    if existing >= 10:
        return

    if API_KEY:
        added = 0
        for sport, sport_key in SPORT_KEYS.items():
            cache_key = f"odds_{sport_key}"
            data = _get_cached(cache_key)
            if data is None:
                data = _fetch_odds_api(sport_key)
                if data:
                    _set_cached(cache_key, data)
            if not data:
                continue
            for event in data:
                if db.query(Game).filter(Game.api_id == event["id"]).first():
                    continue
                parsed = _parse_api_game(event, sport)
                if parsed:
                    db.add(Game(**parsed))
                    added += 1
        if added > 0:
            db.commit()
            return

    _seed_mock_games(db, count_per_sport)


def settle_games(db: Session):
    now = datetime.utcnow()
    pending_games = (
        db.query(Game)
        .filter(Game.status == "upcoming", Game.commence_time <= now)
        .all()
    )

    settled_game_ids = set()

    for game in pending_games:
        scored = False

        if API_KEY and game.api_id:
            cache_key = f"scores_{game.sport}"
            scores_data = _get_cached(cache_key)
            if scores_data is None:
                sport_key = SPORT_KEYS.get(game.sport)
                if sport_key:
                    scores_data = _fetch_scores_api(sport_key)
                    if scores_data:
                        _set_cached(cache_key, scores_data, SCORE_CACHE_TTL)
            if scores_data:
                for ev in scores_data:
                    if ev.get("id") == game.api_id and ev.get("completed"):
                        for s in ev.get("scores", []):
                            if s["name"] == game.home_team:
                                game.home_score = int(s["score"])
                            elif s["name"] == game.away_team:
                                game.away_score = int(s["score"])
                        scored = True
                        break

        if not scored:
            lo, hi = SCORE_RANGES.get(game.sport, (0, 10))
            game.home_score = random.randint(lo, hi)
            game.away_score = random.randint(lo, hi)

        game.status = "final"
        settled_game_ids.add(game.id)

        for bet in game.bets:
            if bet.status != "pending":
                continue
            won = _evaluate_bet(bet, game)
            if won is None:
                bet.status = "push"
                bet.user.balance += bet.amount
            elif won:
                bet.status = "won"
                bet.user.balance += bet.potential_payout
            else:
                bet.status = "lost"
            bet.settled_at = now

    if settled_game_ids:
        _settle_parlays(db, settled_game_ids, now)

    db.commit()


def _settle_parlays(db: Session, settled_game_ids: set, now: datetime):
    affected_legs = (
        db.query(ParlayLeg)
        .filter(ParlayLeg.game_id.in_(settled_game_ids), ParlayLeg.status == "pending")
        .all()
    )
    parlay_ids = set()
    for leg in affected_legs:
        game = leg.game
        won = _evaluate_bet_raw(leg.bet_type, leg.selection, game)
        if won is None:
            leg.status = "push"
        elif won:
            leg.status = "won"
        else:
            leg.status = "lost"
        parlay_ids.add(leg.parlay_id)

    for pid in parlay_ids:
        parlay = db.query(Parlay).get(pid)
        if not parlay or parlay.status != "pending":
            continue
        statuses = [l.status for l in parlay.legs]
        if "pending" in statuses:
            continue
        if "lost" in statuses:
            parlay.status = "lost"
        else:
            parlay.status = "won"
            parlay.user.balance += parlay.potential_payout
        parlay.settled_at = now


def _evaluate_bet(bet, game):
    return _evaluate_bet_raw(bet.bet_type, bet.selection, game)


def _evaluate_bet_raw(bet_type, selection, game):
    h, a = game.home_score, game.away_score
    if bet_type == "moneyline":
        if h == a:
            return None
        return (h > a) if selection == "home" else (a > h)
    elif bet_type == "spread":
        if selection == "home":
            diff = (h + game.spread_home) - a
        else:
            diff = (a + game.spread_away) - h
        if diff == 0:
            return None
        return diff > 0
    elif bet_type == "total":
        total_score = h + a
        if total_score == game.total_line:
            return None
        return (total_score > game.total_line) if selection == "over" else (total_score < game.total_line)
    return False
