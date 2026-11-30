"""So khớp khuôn mặt bằng ma trận numpy giữ trong RAM (100.000 khuôn mặt ≈ 103 MB).

Mỗi khuôn mặt có 2 vector: SFace (cosine, càng lớn càng giống) và dlib của face_recognition
(khoảng cách Euclid, càng nhỏ càng giống). Một khuôn mặt chỉ được coi là cùng người khi CẢ HAI cùng đạt ngưỡng.
"""
import threading
import time

import numpy as np
from sqlalchemy import func, select

from .db import Face

DIM = 128                         # mỗi bộ nhận diện 128 số
ENCODING_BYTES = 2 * DIM * 4      # SFace + dlib, float32


def split(encoding: bytes) -> tuple[np.ndarray, np.ndarray]:
    """Tách 1 mã khuôn mặt thành (vector SFace, vector dlib)."""
    vector = np.frombuffer(encoding, np.float32)
    return vector[:DIM], vector[DIM:]


class _EventIndex:
    def __init__(self):
        self.lock = threading.Lock()
        self.checked_at = 0.0
        # (face_ids, photo_ids, ma trận SFace N x 128, ma trận dlib N x 128), thay cả bộ một lần
        # để luồng đọc luôn nhất quán
        self.data = (np.empty(0, np.int64), np.empty(0, np.int64),
                     np.empty((0, DIM), np.float32), np.empty((0, DIM), np.float32))


class FaceIndex:
    def __init__(self, session_factory, refresh_seconds: float = 5):
        self.session_factory = session_factory
        self.refresh_seconds = refresh_seconds
        self._events: dict[int, _EventIndex] = {}
        self._lock = threading.Lock()

    def _entry(self, event_id: int) -> _EventIndex:
        with self._lock:
            return self._events.setdefault(event_id, _EventIndex())

    def get(self, event_id: int):
        entry = self._entry(event_id)
        if time.monotonic() - entry.checked_at >= self.refresh_seconds:
            with entry.lock:
                if time.monotonic() - entry.checked_at >= self.refresh_seconds:
                    self._refresh(event_id, entry)
                    entry.checked_at = time.monotonic()
        return entry.data

    def _refresh(self, event_id: int, entry: _EventIndex):
        face_ids, photo_ids, sface, dlib = entry.data
        last = int(face_ids[-1]) if len(face_ids) else 0
        with self.session_factory() as db:
            count, newest = db.execute(
                select(func.count(Face.id), func.max(Face.id)).where(Face.event_id == event_id)).one()
            if count == len(face_ids) and (newest or 0) == last:
                return
            rows = self._load(db, event_id, last)
            if len(face_ids) + len(rows) != count:  # có ảnh bị xoá hoặc xử lý lại: nạp lại toàn bộ
                face_ids, photo_ids, sface, dlib = _EventIndex().data
                rows = self._load(db, event_id, 0)
        if rows:
            added = np.full((len(rows), 2 * DIM), np.nan, np.float32)
            for i, row in enumerate(rows):
                # Dữ liệu của bộ nhận diện cũ (khác kích thước) để NaN: mọi phép so sánh với NaN đều sai,
                # nên không bao giờ khớp nhầm. Cần chạy `index --reindex` để dùng được.
                if len(row[2]) == ENCODING_BYTES:
                    added[i] = np.frombuffer(row[2], np.float32)
            bad = np.abs(np.linalg.norm(added[:, :DIM], axis=1) - 1) > 1e-3  # vector SFace luôn dài 1
            added[bad] = np.nan
            face_ids = np.concatenate([face_ids, np.array([r[0] for r in rows], np.int64)])
            photo_ids = np.concatenate([photo_ids, np.array([r[1] for r in rows], np.int64)])
            sface = np.vstack([sface, added[:, :DIM]])
            dlib = np.vstack([dlib, added[:, DIM:]])
        entry.data = (face_ids, photo_ids, sface, dlib)

    @staticmethod
    def _load(db, event_id, after_id):
        stmt = (select(Face.id, Face.photo_id, Face.encoding)
                .where(Face.event_id == event_id, Face.id > after_id).order_by(Face.id))
        return db.execute(stmt).all()

    def search(self, event_id: int, queries: list[bytes], threshold: float, tolerance: float, mode: str = "any"):
        """Trả về [(photo_id, độ giống, [chỉ số người khớp])], ảnh giống nhất xếp trước.

        Khớp khi cosine SFace >= `threshold` VÀ khoảng cách dlib <= `tolerance`.
        Độ giống (0..1, để xếp hạng) là trung bình của cosine SFace và (1 - khoảng cách dlib).

        mode="any": ảnh có ít nhất 1 người đã chọn. mode="all": ảnh có đủ tất cả,
        mỗi người phải khớp với một khuôn mặt khác nhau.
        """
        face_ids, photo_ids, sface, dlib = self.get(event_id)
        # photo_id -> {chỉ số người: {face_id: độ giống}}
        hits: dict[int, dict[int, dict[int, float]]] = {}
        for person, encoding in enumerate(queries):
            if not len(face_ids):
                break
            query_s, query_d = split(encoding)
            score = sface @ query_s
            dist = np.linalg.norm(dlib - query_d, axis=1)
            for i in np.nonzero((score >= threshold) & (dist <= tolerance))[0]:
                people = hits.setdefault(int(photo_ids[i]), {})
                people.setdefault(person, {})[int(face_ids[i])] = float(score[i] + 1 - dist[i]) / 2

        results = []
        for photo_id, people in hits.items():
            if mode == "all" and (len(people) < len(queries) or not _distinct(people)):
                continue
            best = [max(faces.values()) for faces in people.values()]
            results.append((photo_id, sum(best) / len(best), sorted(people)))
        results.sort(key=lambda r: (-len(r[2]), -r[1]))
        return results


def _distinct(people: dict[int, dict[int, float]]) -> bool:
    """Mỗi người có gán được một khuôn mặt riêng không (ghép cặp hai phía)."""
    owner: dict[int, int] = {}

    def assign(person, seen):
        for face in people[person]:
            if face not in seen:
                seen.add(face)
                if face not in owner or assign(owner[face], seen):
                    owner[face] = person
                    return True
        return False

    return all(assign(person, set()) for person in people)
