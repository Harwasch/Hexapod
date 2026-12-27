from sqlalchemy import update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.api.v1.scenes import scene
from app.models.scene import Scene


def test_locked_head_sees_a_version_another_writer_committed(db: Session, engine: Engine) -> None:
    # A match loads the place while ranking candidates, then locks it to publish.
    # If a worker appends in between, the lock must hand back the new version.
    place = Scene(name="Room", phone_owned=True, version=143)
    db.add(place)
    db.commit()
    assert scene(db, place.id).version == 143
    with engine.begin() as other:
        other.execute(update(Scene).where(Scene.id == place.id).values(version=144))
    assert scene(db, place.id, lock=True).version == 144
    db.rollback()
