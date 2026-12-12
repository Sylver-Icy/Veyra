import logging
from datetime import datetime, timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from pytz import timezone

from services.shop_services import prepare_daily_shops
from services.jobs_services import ENERGY_TICK_MINUTES, regen_energy_for_all
from services.loan_services import send_due_loan_reminders
from services.referral_notifications import process_referrals
from services.alchemy_services import decay_all_strain
from services.battle.wager_services import recover_expired_pvp_wagers

from utils.embeds.leaderboard.weeklyleaderboard import send_weekly_leaderboard
from utils.embeds.lottery.sendlottery import send_lottery, send_result

logger = logging.getLogger(__name__)
DAILY_SHOPS_JOB_ID = "prepare_daily_shops"

scheduler = AsyncIOScheduler(
    job_defaults={
        "coalesce": True,              # if missed multiple runs -> run once
        "misfire_grace_time": 86400,   # if missed midnight -> still run within 24h
        "max_instances": 1,            # avoid overlapping runs
    }
)

# Run every day at 00:00 (midnight)
midnight_trigger = CronTrigger(hour=0, minute=0, timezone=timezone("UTC"))

def schedule_jobs(bot):
    """Registers all recurring background jobs."""
    # Daily jobs
    scheduler.add_job(
        run_daily_shop_preparation,
        id=DAILY_SHOPS_JOB_ID,
        trigger=midnight_trigger,
        next_run_time=datetime.now(timezone("UTC")),
        replace_existing=True,
    )
    # The job records one result per Sunday UTC and retries pending posts every minute.
    scheduler.add_job(
        send_weekly_leaderboard,
        id="send_weekly_leaderboard",
        trigger=CronTrigger(minute="*", timezone=timezone("UTC")),
        next_run_time=datetime.now(timezone("UTC")),
        args=[bot],
        replace_existing=True,
    )
    scheduler.add_job(
        send_lottery,
        id="send_lottery_weekend",
        trigger=CronTrigger(day_of_week="sat,sun", hour=0, minute=0, timezone=timezone("UTC")),
        args=[bot],
        replace_existing=True,
    )
    scheduler.add_job(
        send_lottery,
        id="send_lottery_weekday",
        trigger=CronTrigger(day_of_week="mon-fri", hour=0, minute=0, timezone=timezone("UTC")),
        args=[bot],
        replace_existing=True,
    )
    scheduler.add_job(
        send_result,
        id="send_result",
        trigger=midnight_trigger,
        args=[bot],
        replace_existing=True,
    )
    scheduler.add_job(
        send_result,
        id="retry_lottery_results",
        trigger=IntervalTrigger(minutes=1),
        next_run_time=datetime.now(timezone("UTC")),
        args=[bot],
        replace_existing=True,
    )
    scheduler.add_job(
        process_referrals,
        id="process_referrals",
        trigger=IntervalTrigger(minutes=1),
        next_run_time=datetime.now(timezone("UTC")),
        args=[bot],
        replace_existing=True,
    )
    scheduler.add_job(
        recover_expired_pvp_wagers,
        id="recover_expired_pvp_wagers",
        trigger=IntervalTrigger(minutes=1),
        next_run_time=datetime.now(timezone("UTC")),
        replace_existing=True,
    )
    scheduler.add_job(
        regen_energy_for_all,
        id="regen_energy_for_all",
        trigger=CronTrigger(minute=f"*/{ENERGY_TICK_MINUTES}", timezone=timezone("UTC")),
        args=[bot],
        replace_existing=True,
    )
    scheduler.add_job(
        decay_all_strain,
        id="decay_all_strain",
        trigger=IntervalTrigger(minutes=25, start_date=None),
        replace_existing=True,
    )
    scheduler.add_job(
        send_due_loan_reminders,
        id="send_due_loan_reminders",
        trigger=midnight_trigger,
        args=[bot],
        replace_existing=True,
    )



def run_daily_shop_preparation():
    try:
        prepare_daily_shops()
    except Exception:
        logger.exception("Daily shop preparation failed. Retrying in one minute.")
        scheduler.modify_job(
            DAILY_SHOPS_JOB_ID, next_run_time=datetime.now(timezone("UTC")) + timedelta(minutes=1)
        )
