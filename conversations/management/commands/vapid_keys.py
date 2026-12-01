from django.core.management.base import BaseCommand

from conversations import push


class Command(BaseCommand):
    help = (
        "Make a new VAPID key for push on phones (conversations.push): put the private key in "
        "WEB_PUSH_VAPID_PRIVATE_KEY in the server's .env. Only once: a new key makes every device "
        "turn notifications on again."
    )

    def handle(self, *args, **options):
        private = push.new_private_key()
        public = push.public_key(private)
        self.stdout.write(f"WEB_PUSH_VAPID_PRIVATE_KEY={private}")
        self.stdout.write(f"# public key (the site works it out itself): {public}")
