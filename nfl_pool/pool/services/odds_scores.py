"""
Game results from The Odds API scores endpoint — https://the-odds-api.com
Replaces ESPN for sync_scores because ESPN 403s requests from Railway.

Cost: 2 credits per call with daysFrom set. One daily run = ~60 credits/month,
on top of sync_odds' ~30, well under the 500/month free tier.
daysFrom maxes out at 3, so if the cron misses 3+ days in a row, older results
must be re-entered in the admin.
"""
import requests
from django.conf import settings

ODDS_SCORES_URL = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl/scores/"
MAX_DAYS_FROM = 3


def fetch_scores(days_from: int = MAX_DAYS_FROM) -> list:
    """Raw list of NFL games from the last `days_from` days (plus live/upcoming)."""
    response = requests.get(
        ODDS_SCORES_URL,
        params={
            "apiKey": settings.ODDS_API_KEY,
            "daysFrom": days_from,
            "dateFormat": "iso",
        },
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def parse_results(data: list) -> list:
    """
    Keep only completed games and work out the winner:
    {home_team, away_team, commence_time, winner ('home' | 'away' | 'tie')}
    """
    results = []
    for game in data:
        try:
            if not game.get("completed") or not game.get("scores"):
                continue
            points = {s["name"]: int(s["score"]) for s in game["scores"]}
            home_pts = points[game["home_team"]]
            away_pts = points[game["away_team"]]
        except (KeyError, TypeError, ValueError):
            # One malformed game shouldn't drop the rest.
            continue

        if home_pts > away_pts:
            winner = "home"
        elif away_pts > home_pts:
            winner = "away"
        else:
            winner = "tie"

        results.append({
            "home_team": game["home_team"],
            "away_team": game["away_team"],
            "commence_time": game["commence_time"],
            "winner": winner,
        })
    return results
