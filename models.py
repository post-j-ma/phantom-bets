from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from database import Base

STARTING_BALANCE = 100_000.00

AVATAR_COLORS = [
    "#ef4444", "#f97316", "#f59e0b", "#84cc16", "#22c55e",
    "#10b981", "#14b8a6", "#06b6d4", "#0ea5e9", "#3b82f6",
    "#6366f1", "#8b5cf6", "#a855f7", "#d946ef", "#ec4899",
]


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(32), unique=True, nullable=False, index=True)
    password_hash = Column(String(128), nullable=False)
    balance = Column(Float, default=STARTING_BALANCE)
    total_deposited = Column(Float, default=STARTING_BALANCE)
    reload_count = Column(Integer, default=0)
    is_pure = Column(Boolean, default=True)
    is_admin = Column(Boolean, default=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    bets = relationship("Bet", back_populates="user")
    parlays = relationship("Parlay", back_populates="user")

    @property
    def net_profit(self):
        return self.balance - self.total_deposited

    @property
    def roi(self):
        if self.total_deposited == 0:
            return 0
        return (self.net_profit / self.total_deposited) * 100

    @property
    def initials(self):
        return self.username[:2].upper()

    @property
    def avatar_color(self):
        return AVATAR_COLORS[hash(self.username) % len(AVATAR_COLORS)]


class Game(Base):
    __tablename__ = "games"

    id = Column(Integer, primary_key=True)
    sport = Column(String(16), nullable=False, index=True)
    home_team = Column(String(64), nullable=False)
    away_team = Column(String(64), nullable=False)
    commence_time = Column(DateTime, nullable=False)
    status = Column(String(16), default="upcoming")
    home_score = Column(Integer, default=0)
    away_score = Column(Integer, default=0)
    home_ml = Column(Integer, default=-110)
    away_ml = Column(Integer, default=-110)
    spread_home = Column(Float, default=-1.5)
    spread_away = Column(Float, default=1.5)
    total_line = Column(Float, default=45.5)
    over_odds = Column(Integer, default=-110)
    under_odds = Column(Integer, default=-110)
    spread_home_odds = Column(Integer, default=-110)
    spread_away_odds = Column(Integer, default=-110)
    api_id = Column(String(64), nullable=True, unique=True)

    bets = relationship("Bet", back_populates="game")


class Bet(Base):
    __tablename__ = "bets"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    game_id = Column(Integer, ForeignKey("games.id"), nullable=False)
    bet_type = Column(String(16), nullable=False)
    selection = Column(String(64), nullable=False)
    odds = Column(Integer, nullable=False)
    amount = Column(Float, nullable=False)
    potential_payout = Column(Float, nullable=False)
    status = Column(String(16), default="pending")
    placed_at = Column(DateTime, default=datetime.utcnow)
    settled_at = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="bets")
    game = relationship("Game", back_populates="bets")


class Parlay(Base):
    __tablename__ = "parlays"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    amount = Column(Float, nullable=False)
    total_odds_american = Column(Integer, nullable=False)
    potential_payout = Column(Float, nullable=False)
    status = Column(String(16), default="pending")
    placed_at = Column(DateTime, default=datetime.utcnow)
    settled_at = Column(DateTime, nullable=True)

    user = relationship("User", back_populates="parlays")
    legs = relationship("ParlayLeg", back_populates="parlay", cascade="all, delete-orphan")


class PageView(Base):
    __tablename__ = "page_views"

    id = Column(Integer, primary_key=True)
    path = Column(String(256), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)


class ParlayLeg(Base):
    __tablename__ = "parlay_legs"

    id = Column(Integer, primary_key=True)
    parlay_id = Column(Integer, ForeignKey("parlays.id"), nullable=False)
    game_id = Column(Integer, ForeignKey("games.id"), nullable=False)
    bet_type = Column(String(16), nullable=False)
    selection = Column(String(64), nullable=False)
    odds = Column(Integer, nullable=False)
    status = Column(String(16), default="pending")

    parlay = relationship("Parlay", back_populates="legs")
    game = relationship("Game")
