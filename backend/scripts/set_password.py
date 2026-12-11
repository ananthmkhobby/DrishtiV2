"""Set (or create) a teacher login: python scripts/set_password.py teacher@school.org "Name" """
import asyncio
import getpass
import sys

from sqlalchemy import func, select

from app.database import _get_session_factory
from app.models.teacher import Teacher
from app.security import hash_password


async def main(email: str, name: str) -> None:
    password = getpass.getpass("New password (min 10 chars): ")
    if len(password) < 10 or password != getpass.getpass("Repeat: "):
        sys.exit("Passwords differ or are too short.")
    async with _get_session_factory()() as db:
        t = (await db.execute(select(Teacher).where(func.lower(Teacher.email) == email.lower()))).scalars().first()
        if t is None:
            t = Teacher(name=name, email=email.lower())
            db.add(t)
        t.password_hash = hash_password(password)
        t.is_active = True
        await db.commit()
        print(f"OK: {t.email} ({t.id})")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1], sys.argv[2]))
