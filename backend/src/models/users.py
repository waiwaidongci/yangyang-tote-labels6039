from uuid import uuid4

from src.models import get_repository


def by_username(conn, username):
    return get_repository().user_by_username(username)


def by_id(conn, user_id):
    return get_repository().user_by_id(user_id)


def insert(conn, username, role, digest):
    get_repository().insert_user(str(uuid4()), username, role, digest)
