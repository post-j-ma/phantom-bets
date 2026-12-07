import json
import os
from collections import defaultdict
from datetime import datetime

from fastapi import Depends, FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from passlib.hash import bcrypt
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from database import get_db, init_db
from models import STARTING_BALANCE, Bet, Game, PageView, Parlay, ParlayLeg, User
from odds_service import american_to_decimal, seed_games, settle_games

app = FastAPI()
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("SESSION_SECRET", "phantom-bets-secret-change-me"))
app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")


def format_odds(value):
    v = int(value)
    return f"+{v}" if v > 0 else str(v)


def format_currency(value):
    v = float(value)
    sign = "-" if v < 0 else ""
    return f"{sign}${abs(v):,.2f}"


def timeuntil(dt):
    if dt is None:
        return ""
    now = datetime.utcnow()
    diff = dt - now
    if diff.total_seconds() < 0:
        return "Final"
    hours = int(diff.total_seconds() // 3600)
    minutes = int((diff.total_seconds() % 3600) // 60)
    if hours >= 24:
        days = hours // 24
        return f"{days}d {hours % 24}h"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def format_spread(value):
    v = float(value)
    if v > 0:
        return f"+{v:g}"
    return f"{v:g}"


def avatar_svg(user, size=32):
    color = user.avatar_color
    initials = user.initials
    return Markup(
        f'<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}" class="rounded-full flex-shrink-0">'
        f'<rect width="{size}" height="{size}" rx="{size // 2}" fill="{color}"/>'
        f'<text x="50%" y="50%" dy=".1em" fill="white" font-size="{size * 0.4}" '
        f'font-weight="700" font-family="Inter,sans-serif" text-anchor="middle" dominant-baseline="central">'
        f'{initials}</text></svg>'
    )


templates.env.filters["format_odds"] = format_odds
templates.env.filters["currency"] = format_currency
templates.env.filters["timeuntil"] = timeuntil
templates.env.filters["format_spread"] = format_spread
templates.env.globals["avatar_svg"] = avatar_svg


def get_current_user(request: Request, db: Session) -> User | None:
    user_id = request.session.get("user_id")
    if user_id is None:
        return None
    return db.query(User).get(user_id)


def calc_payout(amount: float, odds: int) -> float:
    if odds < 0:
        return amount * (100 / abs(odds)) + amount
    return amount * (odds / 100) + amount


def calc_parlay_payout(amount: float, legs_odds: list[int]) -> tuple[int, float]:
    combined_decimal = 1.0
    for odds in legs_odds:
        combined_decimal *= american_to_decimal(odds)
    payout = round(amount * combined_decimal, 2)
    if combined_decimal >= 2.0:
        american = round((combined_decimal - 1) * 100)
    else:
        american = round(-100 / (combined_decimal - 1))
    return american, payout


def get_bet_stats(db: Session, user_id: int) -> dict:
    bets = db.query(Bet).filter(Bet.user_id == user_id).all()
    wins = sum(1 for b in bets if b.status == "won")
    losses = sum(1 for b in bets if b.status == "lost")
    pushes = sum(1 for b in bets if b.status == "push")
    pending = sum(1 for b in bets if b.status == "pending")
    total_wagered = sum(b.amount for b in bets)
    total_won = sum(b.potential_payout for b in bets if b.status == "won")
    settled = wins + losses
    return {
        "total_bets": len(bets),
        "wins": wins,
        "losses": losses,
        "pushes": pushes,
        "pending": pending,
        "total_wagered": total_wagered,
        "total_won": total_won,
        "win_rate": round((wins / settled) * 100, 1) if settled > 0 else 0,
    }


def get_sport_stats(db: Session, user_id: int) -> dict:
    bets = (
        db.query(Bet)
        .join(Game)
        .filter(Bet.user_id == user_id, Bet.status.in_(["won", "lost", "push"]))
        .all()
    )
    sports = defaultdict(lambda: {"bets": 0, "wins": 0, "net": 0.0})
    for b in bets:
        s = sports[b.game.sport]
        s["bets"] += 1
        if b.status == "won":
            s["wins"] += 1
            s["net"] += b.potential_payout - b.amount
        elif b.status == "lost":
            s["net"] -= b.amount
    for s in sports.values():
        s["win_rate"] = round((s["wins"] / s["bets"]) * 100, 1) if s["bets"] > 0 else 0
    return dict(sports)


@app.on_event("startup")
def startup():
    init_db()
    db = next(get_db())
    try:
        seed_games(db)
    finally:
        db.close()


def flash(request: Request, message: str, category: str = "info"):
    if "_messages" not in request.session:
        request.session["_messages"] = []
    request.session["_messages"].append({"text": message, "category": category})


def get_flashed(request: Request):
    return request.session.pop("_messages", [])


# --- Auth routes ---

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if user:
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse("login.html", {
        "request": request, "user": None, "messages": get_flashed(request),
    })


@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == username).first()
    if not user or not bcrypt.verify(password[:72], user.password_hash):
        flash(request, "Invalid username or password.", "error")
        return RedirectResponse("/login", status_code=302)
    request.session["user_id"] = user.id
    return RedirectResponse("/dashboard", status_code=302)


@app.post("/register")
def register(request: Request, username: str = Form(...), password: str = Form(...), db: Session = Depends(get_db)):
    if len(username) < 3 or len(username) > 20:
        flash(request, "Username must be 3-20 characters.", "error")
        return RedirectResponse("/login", status_code=302)
    if len(password) < 4:
        flash(request, "Password must be at least 4 characters.", "error")
        return RedirectResponse("/login", status_code=302)
    existing = db.query(User).filter(User.username == username).first()
    if existing:
        flash(request, "Username already taken.", "error")
        return RedirectResponse("/login", status_code=302)
    is_first_user = db.query(User).count() == 0
    user = User(username=username, password_hash=bcrypt.hash(password[:72]), is_admin=is_first_user)
    db.add(user)
    db.commit()
    request.session["user_id"] = user.id
    flash(request, f"Welcome to Phantom Bets, {username}! You start with $100,000.", "success")
    return RedirectResponse("/dashboard", status_code=302)


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=302)


# --- Main routes ---

@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return RedirectResponse("/dashboard", status_code=302)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, sport: str = Query(None), db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    settle_games(db)
    seed_games(db)
    query = db.query(Game).filter(Game.status == "upcoming").order_by(Game.commence_time)
    if sport:
        query = query.filter(Game.sport == sport)
    games = query.all()
    games_by_sport = defaultdict(list)
    for g in games:
        games_by_sport[g.sport].append(g)
    sports = ["NFL", "NBA", "NHL", "MLB"]
    return templates.TemplateResponse("dashboard.html", {
        "request": request, "user": user, "messages": get_flashed(request),
        "games_by_sport": dict(games_by_sport), "sports": sports, "active_sport": sport,
    })


@app.get("/game/{game_id}", response_class=HTMLResponse)
def game_page(request: Request, game_id: int, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    game = db.query(Game).get(game_id)
    if not game:
        flash(request, "Game not found.", "error")
        return RedirectResponse("/dashboard", status_code=302)
    return templates.TemplateResponse("game.html", {
        "request": request, "user": user, "messages": get_flashed(request), "game": game,
    })


@app.post("/bet")
def place_bet(
    request: Request,
    game_id: int = Form(...),
    bet_type: str = Form(...),
    selection: str = Form(...),
    odds: int = Form(...),
    amount: float = Form(...),
    db: Session = Depends(get_db),
):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    game = db.query(Game).get(game_id)
    if not game or game.status != "upcoming":
        flash(request, "This game is no longer available for betting.", "error")
        return RedirectResponse("/dashboard", status_code=302)
    if amount <= 0:
        flash(request, "Bet amount must be positive.", "error")
        return RedirectResponse(f"/game/{game_id}", status_code=302)
    if amount > user.balance:
        flash(request, f"Insufficient balance. You have {format_currency(user.balance)}.", "error")
        return RedirectResponse(f"/game/{game_id}", status_code=302)
    payout = round(calc_payout(amount, odds), 2)
    bet = Bet(
        user_id=user.id, game_id=game_id, bet_type=bet_type,
        selection=selection, odds=odds, amount=amount, potential_payout=payout,
    )
    user.balance -= amount
    db.add(bet)
    db.commit()
    flash(request, f"Bet placed! {bet_type.title()} {selection} for {format_currency(amount)}. Potential payout: {format_currency(payout)}", "success")
    return RedirectResponse("/bets", status_code=302)


@app.get("/bets", response_class=HTMLResponse)
def bets_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    settle_games(db)
    bets = db.query(Bet).filter(Bet.user_id == user.id).order_by(Bet.placed_at.desc()).all()
    parlays = db.query(Parlay).filter(Parlay.user_id == user.id).order_by(Parlay.placed_at.desc()).all()
    stats = get_bet_stats(db, user.id)
    return templates.TemplateResponse("bets.html", {
        "request": request, "user": user, "messages": get_flashed(request),
        "bets": bets, "parlays": parlays, "stats": stats,
    })


@app.post("/reload")
def reload_balance(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    user.balance += STARTING_BALANCE
    user.total_deposited += STARTING_BALANCE
    user.reload_count += 1
    user.is_pure = False
    db.commit()
    flash(request, f"Reloaded {format_currency(STARTING_BALANCE)}! Total reloads: {user.reload_count}", "success")
    return RedirectResponse("/dashboard", status_code=302)


@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    settle_games(db)
    stats = get_bet_stats(db, user.id)
    sport_stats = get_sport_stats(db, user.id)
    recent_bets = db.query(Bet).filter(Bet.user_id == user.id).order_by(Bet.placed_at.desc()).limit(10).all()
    return templates.TemplateResponse("profile.html", {
        "request": request, "user": user, "messages": get_flashed(request),
        "stats": stats, "sport_stats": sport_stats, "recent_bets": recent_bets,
    })


@app.get("/leaderboard", response_class=HTMLResponse)
def leaderboard_page(request: Request, tab: str = Query("pure"), db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    pure_leaders = db.query(User).filter(User.is_pure == True).order_by(User.balance.desc()).limit(50).all()
    open_leaders = db.query(User).order_by(User.balance.desc()).limit(50).all()
    return templates.TemplateResponse("leaderboard.html", {
        "request": request, "user": user, "messages": get_flashed(request),
        "pure_leaders": pure_leaders, "open_leaders": open_leaders, "active_tab": tab,
    })


# --- Parlay routes ---

@app.get("/parlay", response_class=HTMLResponse)
def parlay_page(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    games = db.query(Game).filter(Game.status == "upcoming").all()
    games_dict = {
        g.id: {
            "id": g.id, "sport": g.sport,
            "home_team": g.home_team, "away_team": g.away_team,
            "home_ml": g.home_ml, "away_ml": g.away_ml,
            "spread_home": g.spread_home, "spread_away": g.spread_away,
            "spread_home_odds": g.spread_home_odds, "spread_away_odds": g.spread_away_odds,
            "total_line": g.total_line, "over_odds": g.over_odds, "under_odds": g.under_odds,
        }
        for g in games
    }
    parlays = db.query(Parlay).filter(Parlay.user_id == user.id).order_by(Parlay.placed_at.desc()).limit(20).all()
    return templates.TemplateResponse("parlay.html", {
        "request": request, "user": user, "messages": get_flashed(request),
        "games_map": games_dict, "parlays": parlays,
    })


@app.post("/api/parlay")
async def place_parlay(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return JSONResponse({"error": "Not logged in"}, status_code=401)

    body = await request.json()
    legs_data = body.get("legs", [])
    amount = float(body.get("amount", 0))

    if len(legs_data) < 2:
        return JSONResponse({"error": "Parlay requires at least 2 legs."}, status_code=400)
    if amount <= 0:
        return JSONResponse({"error": "Amount must be positive."}, status_code=400)
    if amount > user.balance:
        return JSONResponse({"error": f"Insufficient balance. You have {format_currency(user.balance)}."}, status_code=400)

    seen_games = set()
    legs_odds = []
    validated_legs = []

    for leg in legs_data:
        gid = int(leg["game_id"])
        if gid in seen_games:
            return JSONResponse({"error": "Cannot have multiple bets on the same game in a parlay."}, status_code=400)
        seen_games.add(gid)

        game = db.query(Game).get(gid)
        if not game or game.status != "upcoming":
            return JSONResponse({"error": f"Game {gid} is not available."}, status_code=400)

        odds = int(leg["odds"])
        legs_odds.append(odds)
        validated_legs.append({
            "game_id": gid,
            "bet_type": leg["bet_type"],
            "selection": leg["selection"],
            "odds": odds,
        })

    total_american, payout = calc_parlay_payout(amount, legs_odds)

    parlay = Parlay(
        user_id=user.id,
        amount=amount,
        total_odds_american=total_american,
        potential_payout=payout,
    )
    db.add(parlay)
    db.flush()

    for vl in validated_legs:
        db.add(ParlayLeg(parlay_id=parlay.id, **vl))

    user.balance -= amount
    db.commit()

    return JSONResponse({
        "success": True,
        "message": f"Parlay placed! {len(validated_legs)} legs for {format_currency(amount)}. Potential payout: {format_currency(payout)}",
        "parlay_id": parlay.id,
    })


@app.middleware("http")
async def track_page_views(request: Request, call_next):
    response = await call_next(request)
    path = request.url.path
    if not path.startswith("/static") and not path.startswith("/api") and response.status_code == 200:
        try:
            db = next(get_db())
            user_id = request.session.get("user_id")
            db.add(PageView(path=path, user_id=user_id))
            db.commit()
            db.close()
        except Exception:
            pass
    return response


# --- Admin stats ---

@app.get("/admin/stats", response_class=HTMLResponse)
def admin_stats(request: Request, db: Session = Depends(get_db)):
    user = get_current_user(request, db)
    if not user:
        return RedirectResponse("/login", status_code=302)
    if not user.is_admin:
        flash(request, "Admin access only.", "error")
        return RedirectResponse("/dashboard", status_code=302)

    from sqlalchemy import func, cast, Date

    total_users = db.query(func.count(User.id)).scalar()
    total_bets = db.query(func.count(Bet.id)).scalar()
    total_parlays = db.query(func.count(Parlay.id)).scalar()
    total_wagered = db.query(func.coalesce(func.sum(Bet.amount), 0)).scalar()
    parlay_wagered = db.query(func.coalesce(func.sum(Parlay.amount), 0)).scalar()
    total_reloads = db.query(func.coalesce(func.sum(User.reload_count), 0)).scalar()
    pure_users = db.query(func.count(User.id)).filter(User.is_pure == True).scalar()
    total_page_views = db.query(func.count(PageView.id)).scalar()

    today = datetime.utcnow().date()
    from datetime import timedelta

    signups_7d = []
    bets_7d = []
    views_7d = []
    for i in range(6, -1, -1):
        day = today - timedelta(days=i)
        next_day = day + timedelta(days=1)
        day_dt = datetime(day.year, day.month, day.day)
        next_dt = datetime(next_day.year, next_day.month, next_day.day)

        s = db.query(func.count(User.id)).filter(
            User.created_at >= day_dt, User.created_at < next_dt
        ).scalar()
        b = db.query(func.count(Bet.id)).filter(
            Bet.placed_at >= day_dt, Bet.placed_at < next_dt
        ).scalar()
        v = db.query(func.count(PageView.id)).filter(
            PageView.timestamp >= day_dt, PageView.timestamp < next_dt
        ).scalar()
        signups_7d.append({"date": day.strftime("%m/%d"), "count": s})
        bets_7d.append({"date": day.strftime("%m/%d"), "count": b})
        views_7d.append({"date": day.strftime("%m/%d"), "count": v})

    top_pages = (
        db.query(PageView.path, func.count(PageView.id).label("hits"))
        .group_by(PageView.path)
        .order_by(func.count(PageView.id).desc())
        .limit(10)
        .all()
    )

    top_bettors = (
        db.query(User.username, func.count(Bet.id).label("bet_count"), User.balance)
        .join(Bet, Bet.user_id == User.id)
        .group_by(User.id)
        .order_by(func.count(Bet.id).desc())
        .limit(10)
        .all()
    )

    sport_breakdown = (
        db.query(Game.sport, func.count(Bet.id).label("bet_count"))
        .join(Bet, Bet.game_id == Game.id)
        .group_by(Game.sport)
        .order_by(func.count(Bet.id).desc())
        .all()
    )

    return templates.TemplateResponse("admin_stats.html", {
        "request": request, "user": user, "messages": get_flashed(request),
        "total_users": total_users,
        "total_bets": total_bets,
        "total_parlays": total_parlays,
        "total_wagered": total_wagered + parlay_wagered,
        "total_reloads": total_reloads,
        "pure_users": pure_users,
        "total_page_views": total_page_views,
        "signups_7d": signups_7d,
        "bets_7d": bets_7d,
        "views_7d": views_7d,
        "top_pages": top_pages,
        "top_bettors": top_bettors,
        "sport_breakdown": sport_breakdown,
    })


BASE_URL = "https://phantom-bets-production.up.railway.app"


@app.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt():
    return f"User-agent: *\nAllow: /\nDisallow: /admin/\nDisallow: /api/\nSitemap: {BASE_URL}/sitemap.xml\n"


@app.get("/sitemap.xml", response_class=PlainTextResponse)
def sitemap_xml():
    pages = ["/", "/login", "/leaderboard"]
    urls = "\n".join(
        f"  <url><loc>{BASE_URL}{p}</loc></url>" for p in pages
    )
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}\n</urlset>\n'


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=True)
