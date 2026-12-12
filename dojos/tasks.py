from celery import shared_task

from . import temporary_access


@shared_task
def close_dojo_access() -> int:
    """Every 5 minutes: close temporary access to a dojo whose 12 hours are
    up, or whose holder lost the Dojos area or the background check
    (dojos.temporary_access, DATA_MODEL.md §34). The admin area already
    refuses it at the minute; this records the end."""
    return temporary_access.close_expired()
