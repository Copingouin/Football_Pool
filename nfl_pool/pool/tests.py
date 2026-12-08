from datetime import datetime, timezone as dt_timezone
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase

from pool.models import Game, Season, Week
from pool.services.odds_scores import parse_results


def odds_game(home, away, home_pts, away_pts, completed=True,
              commence="2026-12-06T18:00:00Z"):
    return {
        "home_team": home,
        "away_team": away,
        "commence_time": commence,
        "completed": completed,
        "scores": [
            {"name": home, "score": str(home_pts)},
            {"name": away, "score": str(away_pts)},
        ],
    }


class ParseResultsTests(TestCase):
    def test_winner_home_away_tie(self):
        results = parse_results([
            odds_game("Bears", "Lions", 24, 17),
            odds_game("Jets", "Bills", 10, 31),
            odds_game("Rams", "Seahawks", 20, 20),
        ])
        self.assertEqual([r["winner"] for r in results], ["home", "away", "tie"])

    def test_skips_incomplete_and_malformed(self):
        live = odds_game("Bears", "Lions", 7, 3, completed=False)
        no_scores = {**odds_game("Jets", "Bills", 0, 0), "scores": None}
        bad_score = odds_game("Rams", "Seahawks", "x", 3)
        self.assertEqual(parse_results([live, no_scores, bad_score]), [])


class SyncScoresOddsTests(TestCase):
    def setUp(self):
        season = Season.objects.create(year=2026)
        self.week = Week.objects.create(season=season, week_number=14)
        kickoff = datetime(2026, 12, 6, 18, 0, tzinfo=dt_timezone.utc)
        self.g1 = Game.objects.create(
            week=self.week, home_team="Chicago Bears", away_team="Detroit Lions",
            kickoff=kickoff,
        )
        self.g2 = Game.objects.create(
            week=self.week, home_team="New York Jets", away_team="Buffalo Bills",
            kickoff=kickoff,
        )

    def run_sync(self, data):
        out = StringIO()
        with mock.patch(
            "pool.management.commands.sync_scores.fetch_scores", return_value=data
        ):
            call_command("sync_scores", "--source", "odds", stdout=out)
        return out.getvalue()

    def test_partial_results_update_winner_week_stays_open(self):
        out = self.run_sync([
            odds_game("Chicago Bears", "Detroit Lions", 24, 17),
            odds_game("New York Jets", "Buffalo Bills", 0, 0, completed=False),
        ])
        self.g1.refresh_from_db()
        self.week.refresh_from_db()
        self.assertEqual(self.g1.winner, "home")
        self.assertEqual(self.week.status, Week.STATUS_OPEN)
        self.assertIn("1 results updated", out)

    def test_all_results_complete_week(self):
        self.run_sync([
            odds_game("Chicago Bears", "Detroit Lions", 24, 17),
            odds_game("New York Jets", "Buffalo Bills", 10, 31),
        ])
        self.week.refresh_from_db()
        self.assertEqual(self.week.status, Week.STATUS_COMPLETED)

    def test_unmatched_game_reported_not_fatal(self):
        out = self.run_sync([odds_game("Nowhere FC", "Lions", 1, 0)])
        self.assertIn("No DB match", out)
        self.assertIn("1 unmatched", out)

    def test_api_failure_logged(self):
        out = StringIO()
        with mock.patch(
            "pool.management.commands.sync_scores.fetch_scores",
            side_effect=Exception("401 Unauthorized"),
        ):
            call_command("sync_scores", "--source", "odds", stdout=out)
        self.assertIn("FAILED (401 Unauthorized)", out.getvalue())
