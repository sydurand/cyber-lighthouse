"""Background task scheduler for real-time monitoring and daily summaries."""
import threading
import time
import os
from datetime import datetime, timedelta
from logging_config import logger
from config import Config


class TaskStatus:
    """Track status of a scheduled task."""

    def __init__(self, name: str, task_type: str = "background"):
        self.name = name
        self._task_type = task_type
        self.enabled = True
        self.last_run = None
        self.last_result = None
        self.last_error = None
        self.next_run = None
        self.article_count = 0
        self._lock = threading.Lock()

    def mark_start(self, next_run=None):
        with self._lock:
            self.last_run = datetime.now().isoformat()
            self.next_run = next_run.isoformat() if next_run else None
            self.last_error = None

    def mark_running(self, next_run=None):
        """Mark task as started and currently running (thread-safe)."""
        with self._lock:
            self.last_run = datetime.now().isoformat()
            if next_run is not None:
                self.next_run = next_run.isoformat()
            self.last_error = None
            self.article_count = 0
            self.last_result = "running"

    def set_next_run(self, next_run):
        """Update the next scheduled run time (thread-safe)."""
        with self._lock:
            self.next_run = next_run.isoformat() if next_run else None

    def mark_complete(self, article_count=0, result=None):
        with self._lock:
            self.article_count = article_count
            self.last_result = result or "success"

    def mark_error(self, error: str):
        with self._lock:
            self.last_error = error
            self.last_result = "error"

    def to_dict(self) -> dict:
        with self._lock:
            return {
                "name": self.name,
                "type": getattr(self, "_task_type", "background"),
                "enabled": self.enabled,
                "last_run": self.last_run,
                "last_result": self.last_result,
                "last_error": self.last_error,
                "next_run": self.next_run,
                "article_count": self.article_count,
            }


class TaskScheduler:
    """Background scheduler for real-time monitoring and daily summaries."""

    def __init__(self, realtime_interval: int = None, daily_summary_hour: int = None):
        """
        Initialize the scheduler.

        Args:
            realtime_interval: Seconds between real-time RSS polls (default: 600 = 10min)
            daily_summary_hour: Hour of day to run daily summary (default: 1 = 1 AM)
        """
        # `is None` checks: `or` prevented configuring an explicit 0/1 value
        if realtime_interval is None:
            realtime_interval = int(os.getenv("REALTIME_INTERVAL", "600"))
        if daily_summary_hour is None:
            daily_summary_hour = int(os.getenv("DAILY_SUMMARY_HOUR", "1"))  # 1 AM

        self.realtime_interval = realtime_interval
        self.daily_summary_hour = daily_summary_hour

        self.realtime_status = TaskStatus("Real-time Monitoring")
        self.daily_summary_status = TaskStatus("Daily Summary")
        self.reanalysis_status = TaskStatus("Background Re-analysis")

        self._stop_event = threading.Event()
        self._started = False
        self._realtime_thread = None
        self._daily_thread = None
        self._reanalysis_thread = None
        self._manual_realtime_thread = None
        self._manual_daily_thread = None

        # One run-guard per task: prevents a manual trigger from starting a
        # second concurrent execution of process_new_articles / daily summary
        # (which doubled scraping + AI calls and leaked untracked threads).
        self._realtime_run_lock = threading.Lock()
        self._daily_run_lock = threading.Lock()

    def start(self):
        """Start background task loops."""
        self._started = True
        logger.info(f"Task scheduler started (real-time: every {self.realtime_interval}s, daily summary: {self.daily_summary_hour}:00)")

        self._realtime_thread = threading.Thread(target=self._realtime_loop, daemon=True, name="realtime-monitor")
        self._daily_thread = threading.Thread(target=self._daily_summary_loop, daemon=True, name="daily-summary")
        self._reanalysis_thread = threading.Thread(target=self._reanalysis_loop, daemon=True, name="reanalysis-worker")

        self._realtime_thread.start()
        self._daily_thread.start()
        self._reanalysis_thread.start()

    def stop(self):
        """Stop background task loops."""
        logger.info("Task scheduler stopping...")
        self._stop_event.set()

        if self._realtime_thread:
            self._realtime_thread.join(timeout=30)
        if self._daily_thread:
            self._daily_thread.join(timeout=30)
        if self._reanalysis_thread:
            self._reanalysis_thread.join(timeout=30)
        # Wait for manual-trigger threads too (they are daemon, but joining
        # avoids mid-run work continuing while the scheduler shuts down).
        for manual in (self._manual_realtime_thread, self._manual_daily_thread):
            if manual and manual.is_alive():
                manual.join(timeout=30)

        logger.info("Task scheduler stopped")

    def trigger_realtime_now(self) -> dict:
        """Manually trigger real-time monitoring (refused if one is already running)."""
        if not self._realtime_run_lock.acquire(blocking=False):
            return {"message": "Real-time monitoring is already running", "status": "already_running"}
        try:
            logger.info("Manual trigger: real-time monitoring (background)")
            next_run = datetime.now() + timedelta(seconds=self.realtime_interval)
            self.realtime_status.mark_running(next_run)

            # Run in background so API returns immediately
            thread = threading.Thread(
                target=self._realtime_background,
                daemon=True,
                name="manual-realtime-monitoring"
            )
            thread.start()
            # Keep the guard held by the background thread
            self._manual_realtime_thread = thread
            return {"message": "Real-time monitoring started", "status": "running"}
        except Exception:
            self._realtime_run_lock.release()
            raise

    def _realtime_background(self):
        """Run real-time monitoring in a background thread and update status."""
        try:
            result = self._run_realtime_once()

            if result.get("error"):
                self.realtime_status.mark_error(result["error"])
            else:
                self.realtime_status.mark_complete(article_count=result.get("new_articles", 0))
        finally:
            self._realtime_run_lock.release()

    def trigger_daily_now(self) -> dict:
        """Manually trigger daily summary — runs in background thread (refused if already running)."""
        if not self._daily_run_lock.acquire(blocking=False):
            return {"message": "Daily summary is already running", "status": "already_running"}
        try:
            logger.info("Manual trigger: daily summary (background)")
            self.daily_summary_status.mark_running(
                datetime.now() + timedelta(minutes=2)
            )

            # Run in background so API returns immediately
            thread = threading.Thread(
                target=self._daily_summary_background,
                daemon=True,
                name="manual-daily-summary"
            )
            thread.start()
            self._manual_daily_thread = thread
            return {"message": "Daily summary started", "status": "running"}
        except Exception:
            self._daily_run_lock.release()
            raise

    def _daily_summary_background(self):
        """Run daily summary in a background thread and update status."""
        try:
            result = self._run_daily_summary_once()

            if result.get("error"):
                self.daily_summary_status.mark_error(result["error"])
            else:
                self.daily_summary_status.mark_complete(article_count=result.get("articles_count", 0))
        finally:
            self._daily_run_lock.release()

    def get_status(self) -> dict:
        """Get status of all tasks."""
        return {
            "realtime": self.realtime_status.to_dict(),
            "daily_summary": self.daily_summary_status.to_dict(),
            "reanalysis": self.reanalysis_status.to_dict(),
            "scheduler_running": self._started and not self._stop_event.is_set(),
        }

    def _realtime_loop(self):
        """Background loop for real-time monitoring."""
        logger.info("Real-time monitoring loop started")

        # Defer the first run to allow FastAPI server to boot up responsive
        logger.info("Deferring initial real-time poll by 10s to allow server to become responsive...")
        self._stop_event.wait(10)

        while not self._stop_event.is_set():
            # Skip this cycle if a manual run holds the task lock (prevents
            # two concurrent process_new_articles executions).
            if not self._realtime_run_lock.acquire(blocking=False):
                logger.info("Real-time cycle skipped: a manual run is in progress")
            else:
                try:
                    next_run = datetime.now() + timedelta(seconds=self.realtime_interval)
                    self.realtime_status.mark_start(next_run)

                    result = self._run_realtime_once()

                    if result.get("error"):
                        self.realtime_status.mark_error(result["error"])
                        logger.error(f"Real-time task failed: {result['error']}")
                    else:
                        self.realtime_status.mark_complete(article_count=result.get("new_articles", 0))

                except Exception as e:
                    self.realtime_status.mark_error(str(e))
                    logger.error(f"Real-time loop error: {e}", exc_info=True)
                finally:
                    self._realtime_run_lock.release()

            # Wait for interval or until stop
            self._stop_event.wait(self.realtime_interval)

        logger.info("Real-time monitoring loop stopped")

    def _reanalysis_loop(self):
        """Loop to periodically fix articles that failed AI analysis."""
        # Run every 30 minutes
        interval = 1800 
        logger.info("Re-analysis background loop started")

        # Defer the first run to allow FastAPI server to boot up responsive
        logger.info("Deferring initial re-analysis by 30s to allow server to become responsive...")
        self._stop_event.wait(30)
        
        while not self._stop_event.is_set():
            try:
                next_run = datetime.now() + timedelta(seconds=interval)
                self.reanalysis_status.mark_start(next_run)
                
                from real_time import reprocess_failed_analyses, retry_failed_rapid_alerts
                
                reprocessed_articles_count = reprocess_failed_analyses() or 0
                retried_alerts_count = retry_failed_rapid_alerts() or 0
                
                total_processed = reprocessed_articles_count + retried_alerts_count
                self.reanalysis_status.mark_complete(article_count=total_processed)
                if total_processed > 0:
                    logger.info(f"Background re-analysis: fixed {reprocessed_articles_count} articles, retried {retried_alerts_count} rapid alerts.")
                
            except Exception as e:
                self.reanalysis_status.mark_error(str(e))
                logger.error(f"Re-analysis loop error: {e}")
                
            # Sleep with check for stop event
            self._stop_event.wait(interval)
            
        logger.info("Re-analysis background loop stopped")

    def _daily_summary_loop(self):
        """Background loop for daily summary generation."""
        logger.info(f"Daily summary loop started (scheduled for {self.daily_summary_hour}:00)")

        # Initialize next_run to the first occurrence of the scheduled hour
        now = datetime.now()
        next_run = now.replace(hour=self.daily_summary_hour, minute=0, second=0, microsecond=0)
        if now >= next_run:
            next_run += timedelta(days=1)
        logger.info(f"Next daily summary scheduled for {next_run.strftime('%Y-%m-%d %H:%M:%S')}")

        while not self._stop_event.is_set():
            try:
                now = datetime.now()

                # Check if we should run
                should_run = now >= next_run

                if should_run:
                    if not self._daily_run_lock.acquire(blocking=False):
                        logger.info("Scheduled daily summary skipped: a manual run is in progress")
                    else:
                        try:
                            self.daily_summary_status.mark_start(next_run)

                            result = self._run_daily_summary_once()

                            if result.get("error"):
                                self.daily_summary_status.mark_error(result["error"])
                                logger.error(f"Daily summary failed: {result['error']}")
                            else:
                                self.daily_summary_status.mark_complete(article_count=result.get("articles_count", 0))

                            # Purge stale approved tags (runs once per day)
                            try:
                                from utils import purge_stale_tags_from_json
                                stale_days = int(os.getenv("TAG_STALE_DAYS", "90"))
                                purged = purge_stale_tags_from_json(days_inactive=stale_days)
                                if purged:
                                    logger.info(f"Daily cleanup: purged {len(purged)} stale tag(s)")
                            except Exception as e:
                                logger.warning(f"Stale tag purge failed: {e}")

                            # Proactively expire old AI-cache entries (the 7-day
                            # TTL was only applied lazily on reads, so the cache
                            # file grew unbounded).
                            try:
                                from cache import get_cache
                                get_cache().clear_old_entries(days=7)
                            except Exception as e:
                                logger.warning(f"Cache purge failed: {e}")
                        finally:
                            self._daily_run_lock.release()

                        # Advance to next day
                        next_run += timedelta(days=1)
                        logger.info(f"Next daily summary scheduled for {next_run.strftime('%Y-%m-%d %H:%M:%S')}")

                # Sleep until next check (every 60s)
                self._stop_event.wait(60)

            except Exception as e:
                self.daily_summary_status.mark_error(str(e))
                logger.error(f"Daily summary loop error: {e}", exc_info=True)
                self._stop_event.wait(60)

        logger.info("Daily summary loop stopped")

    @staticmethod
    def _run_realtime_once() -> dict:
        """
        Run real-time monitoring once.

        Returns:
            Dict with results: {"new_articles": N, "grouped_articles": M, ...}
        """
        try:
            from real_time import process_new_articles

            result = process_new_articles() or {}
            logger.info(f"Real-time run complete: {result}")

            # Check for newly auto-approved tags after processing articles
            try:
                from utils import auto_approve_and_persist_tags
                new_tags = auto_approve_and_persist_tags(min_count=3)
                if new_tags:
                    result["new_tags_approved"] = [t["tag"] for t in new_tags]
            except Exception as e:
                logger.warning(f"Auto-approval check failed: {e}")

            return {
                "new_articles": result.get("new_articles", 0),
                "grouped_articles": result.get("articles_queued", 0),
                "failed": result.get("skipped_podcasts", 0),
                "cached": result.get("cached_analyses", 0),
            }
        except Exception as e:
            logger.error(f"Real-time execution failed: {e}", exc_info=True)
            return {"error": str(e)}

    @staticmethod
    def _run_daily_summary_once() -> dict:
        """
        Run daily summary generation once.

        Returns:
            Dict with results: {"articles_count": N, ...}
        """
        try:
            from daily_summary import generate_daily_summary

            result = generate_daily_summary()
            if result:
                logger.info(f"Daily summary complete: {len(result)} chars generated")
                return {
                    "articles_count": 1,
                    "topics_processed": 1,
                    "summary_length": len(result),
                }
            else:
                logger.warning("Daily summary returned no content")
                return {
                    "articles_count": 0,
                    "topics_processed": 0,
                    "note": "No unprocessed topics — topics older than the retention period are skipped. New articles will be picked up on next run."
                }
        except Exception as e:
            logger.error(f"Daily summary execution failed: {e}", exc_info=True)
            return {"error": str(e)}


# Global scheduler instance
_scheduler = None
_scheduler_lock = threading.Lock()


def get_scheduler() -> TaskScheduler:
    """Get or create the global scheduler instance (thread-safe)."""
    global _scheduler
    if _scheduler is None:
        with _scheduler_lock:
            if _scheduler is None:
                _scheduler = TaskScheduler()
    return _scheduler
