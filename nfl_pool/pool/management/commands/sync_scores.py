"""
Sync game results and recalculate user scores for affected weeks.

Source is settings.SCORES_SOURCE (env var SCORES_SOURCE), overridable with --source:
  - 'odds' (default): The Odds API scores endpoint, last 3 days of results.
    Runs once a day on Railway. --week/--year are ignored.
  - 'espn': ESPN scoreboard, per incomplete week. Blocked (403) from Railway.

Usage:
    python manage.py sync_scores                          # default source
    python manage.py sync_scores --source espn --week 3   # ESPN, one week
"""
from django.core.management.base import BaseCommand
from django.utils import timezone

from django.conf import settings

from pool.models import Season, Week, Game, recalculate_week_scores
from pool.services.espn import fetch_week, parse_games
from pool.services.odds import match_game_to_db
from pool.services.odds_scores import fetch_scores, parse_results


class Command(BaseCommand):
    help = "Sync NFL game results and recalculate user scores."

    def add_arguments(self, parser):
        parser.add_argument(
            "--year",
            type=int,
            default=timezone.now().year,
            help="NFL season year (default: current year)",
        )
        parser.add_argument(
            "--week",
            type=int,
            default=None,
            help="Specific week number to sync (default: all incomplete weeks)",
        )
        parser.add_argument(
            "--source",
            choices=["odds", "espn"],
            default=None,
            help="Results source (default: settings.SCORES_SOURCE)",
        )

    def handle(self, *args, **options):
        source = options["source"] or settings.SCORES_SOURCE
        if source == "odds":
            self.sync_from_odds()
        else:
            self.sync_from_espn(options)

    def finish_week(self, week, updated):
        """Recalculate scores and auto-complete the week once every game has a result."""
        recalculate_week_scores(week)
        if not week.games.filter(winner__isnull=True).exists():
            week.status = Week.STATUS_COMPLETED
            week.save(update_fields=["status"])
            self.stdout.write(
                self.style.SUCCESS(f"{week}: {updated} results — week marked COMPLETED")
            )
        else:
            self.stdout.write(self.style.SUCCESS(f"{week}: {updated} results updated"))

    def sync_from_odds(self):
        self.stdout.write("Syncing results from The Odds API (last 3 days)... ", ending="")
        self.stdout.flush()
        try:
            results = parse_results(fetch_scores())
        except Exception as exc:
            self.stdout.write(self.style.ERROR(f"FAILED ({exc})"))
            return
        self.stdout.write(f"{len(results)} completed games")

        updated_by_week = {}
        unmatched = 0
        for r in results:
            game = match_game_to_db(r["home_team"], r["away_team"], r["commence_time"])
            if game is None:
                unmatched += 1
                self.stdout.write(
                    self.style.WARNING(f"  No DB match: {r['away_team']} @ {r['home_team']}")
                )
                continue
            if game.winner == r["winner"]:
                continue
            Game.objects.filter(pk=game.pk).update(winner=r["winner"])
            updated_by_week.setdefault(game.week, 0)
            updated_by_week[game.week] += 1

        if not updated_by_week:
            self.stdout.write("No new results.")
        for week, updated in updated_by_week.items():
            self.finish_week(week, updated)

        self.stdout.write(
            self.style.SUCCESS(f"Score sync done — {unmatched} unmatched.")
        )

    def sync_from_espn(self, options):
        year = options["year"]
        week_filter = options["week"]

        try:
            season = Season.objects.get(year=year)
        except Season.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(
                    f"Season {year} not found — run sync_schedule --year {year} first."
                )
            )
            return

        weeks_qs = season.weeks.exclude(status=Week.STATUS_COMPLETED)
        if week_filter:
            weeks_qs = weeks_qs.filter(week_number=week_filter)

        if not weeks_qs.exists():
            self.stdout.write("No incomplete weeks to sync.")
            return

        for week in weeks_qs.order_by("week_number"):
            self.stdout.write(f"Syncing {week}... ", ending="")
            self.stdout.flush()

            try:
                data = fetch_week(year, week.week_number)
                games = parse_games(data)
            except Exception as exc:
                self.stdout.write(self.style.ERROR(f"FAILED ({exc})"))
                continue

            updated = 0
            for g in games:
                if g["winner"] is None:
                    continue
                rows = Game.objects.filter(
                    espn_id=g["espn_id"],
                    week=week,
                ).update(winner=g["winner"])
                updated += rows

            if updated:
                self.finish_week(week, updated)
            else:
                self.stdout.write("no new results yet")

        self.stdout.write(self.style.SUCCESS("Score sync done."))
