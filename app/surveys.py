"""Khảo sát VĐV làm trước khi nhận e-certificate (giải chạy): làm ngay trên Không gian Runner, kết quả xem trên dashboard.

- Công tắc theo sự kiện: `event_options` khoá `survey.required` = "1" (dashboard > mục Khảo sát). Khi bật,
  VĐV chưa gửi khảo sát thì không xem / tải được chứng nhận (chặn ở máy chủ, kể cả bản gán tay) và không được gửi email
  chứng nhận; gửi xong là mở ngay (giải bật minh chứng thì vẫn cần minh chứng được duyệt / đã nhận huy chương).
- Bộ câu hỏi riêng từng sự kiện: `app_settings` khoá `survey.<event_id>` (JSON). Chưa soạn thì dùng DEFAULT (khảo sát mức
  độ hài lòng HCMIU Run 2026). Loại câu: grid (lưới chấm điểm 1..N theo từng tiêu chí), single (chọn một), multi (chọn
  nhiều), text (tự luận); single / multi có thể có mục "Khác" kèm ô ghi ý kiến.
- Câu trả lời ở bảng `runner_surveys` (mỗi VĐV một dòng, gửi một lần; admin "cho làm lại" = xoá dòng đó). Lựa chọn và
  tiêu chí lưu bằng chữ, nên sửa bộ câu hỏi sau khi đã có người trả lời không làm lệch câu trả lời cũ (thống kê tách
  riêng thành "lựa chọn cũ").
- Dashboard: thống kê (lọc theo cự ly), danh sách từng VĐV đã / chưa gửi, phiếu trả lời của từng người, xuất CSV.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import re
import secrets
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import db as database
from . import features
from .db import AppSetting, EventOption, Runner, RunnerProfile, RunnerSurvey

REQUIRED_KEY = "survey.required"
TYPES = ("grid", "single", "multi", "text")
OTHER = "Khác"
MAX_QUESTIONS = 30
MAX_ITEMS = 20       # tiêu chí của một lưới / lựa chọn của một câu
MAX_TEXT = 2000      # câu tự luận
MAX_OTHER = 300      # ô ghi của mục "Khác"
LIST_LIMIT = 500     # số câu tự luận / ý kiến "Khác" trả về dashboard (CSV có đủ)
PAGE_SIZE = 50       # danh sách từng VĐV trên dashboard
STATUSES = ("all", "done", "none")

DEFAULT = {
    "title": "Khảo sát mức độ hài lòng của vận động viên – HCMIU RUN 2026",
    "intro": ("Ban Tổ chức HCMIU RUN 2026 chân thành cảm ơn sự tham gia và đồng hành của các vận động viên. Nhằm nâng cao "
              "chất lượng công tác tổ chức và mang đến những trải nghiệm tốt hơn trong các mùa giải tiếp theo, Ban Tổ chức "
              "rất mong nhận được những ý kiến đóng góp từ các vận động viên thông qua khảo sát dưới đây."),
    "thanks": ("Cảm ơn bạn đã trở thành một phần của HCMIU RUN 2026. Mỗi bước chạy, mỗi nụ cười và mỗi ý kiến đóng góp của "
               "bạn đều góp phần tạo nên một mùa giải ý nghĩa và một cộng đồng IU năng động, khỏe mạnh, gắn kết.\n\n"
               "RUN FOR JOY – SEE YOU AT HCMIU RUN 2027!"),
    "questions": [
        {"id": "q1", "type": "grid", "required": True,
         "text": "Bạn đánh giá như thế nào về công tác tổ chức HCMIU RUN 2026?",
         "rows": ["Công tác truyền thông và cung cấp thông tin", "Quy trình đăng ký và nhận Race Kit",
                  "Quy trình check-in và nhận huy chương", "Công tác bố trí và điều phối đường chạy",
                  "Công tác đảm bảo an toàn, y tế và tiếp nước", "Chất lượng áo chạy và huy chương",
                  "Thái độ hỗ trợ của BTC và tình nguyện viên", "Không khí và các hoạt động tại sự kiện"],
         "points": 5, "low": "Rất không hài lòng", "high": "Rất hài lòng"},
        {"id": "q2", "type": "single", "required": True, "other": False,
         "text": "Mức độ hài lòng chung của bạn đối với HCMIU RUN 2026?",
         "options": ["Rất hài lòng", "Hài lòng", "Bình thường", "Không hài lòng", "Rất không hài lòng"]},
        {"id": "q3", "type": "multi", "required": True, "other": True,
         "text": "HCMIU RUN 2026 đã mang đến cho bạn những giá trị nào?",
         "options": ["Nâng cao sức khỏe thể chất và tinh thần", "Hình thành thói quen rèn luyện thể thao",
                     "Kết nối bạn bè và cộng đồng IU", "Tăng cường tinh thần gắn kết với Nhà trường",
                     "Có những trải nghiệm vui vẻ và đáng nhớ", "Lan tỏa lối sống tích cực, lành mạnh"]},
        {"id": "q4", "type": "single", "required": True, "other": False,
         "text": "Bạn có sẵn sàng tiếp tục tham gia HCMIU RUN 2027 và giới thiệu giải chạy đến bạn bè, người thân không?",
         "options": ["Chắc chắn có", "Có thể sẽ tham gia và giới thiệu", "Chưa quyết định", "Không"]},
        {"id": "q5", "type": "text", "required": False, "long": True,
         "text": "Bạn có đề xuất hoặc góp ý gì để HCMIU RUN trong những mùa giải tiếp theo được tổ chức chuyên nghiệp "
                 "và hấp dẫn hơn?"},
    ],
}


class SurveyError(Exception):
    """Lỗi hiển thị thẳng cho người dùng (câu trả lời / bộ câu hỏi không hợp lệ)."""


class SurveyConflict(SurveyError):
    """Khảo sát chưa mở, hoặc VĐV đã gửi rồi."""


# ---------- Bộ câu hỏi ----------

def _line(value, limit: int, what: str) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        raise SurveyError(f"{what} dài quá {limit} ký tự.")
    return text


def _para(value, limit: int, what: str) -> str:
    text = re.sub(r"\n{3,}", "\n\n", str(value or "").replace("\r\n", "\n").strip())
    if len(text) > limit:
        raise SurveyError(f"{what} dài quá {limit} ký tự.")
    return text


def _items(values, what: str, low: int, drop: str = "") -> list[str]:
    """Danh sách tiêu chí / lựa chọn: bỏ dòng trống, dòng trùng và dòng `drop` (mục "Khác" đã có sẵn)."""
    if not isinstance(values, list):
        raise SurveyError(f"{what} không hợp lệ.")
    items = []
    for value in values:
        text = _line(value, 200, what)
        if text and text not in items and text.rstrip(".:").casefold() != drop.casefold():
            items.append(text)
    if not low <= len(items) <= MAX_ITEMS:
        raise SurveyError(f"{what}: cần từ {low} đến {MAX_ITEMS} mục.")
    return items


def clean_config(data) -> dict:
    """Kiểm tra và chuẩn hoá bộ câu hỏi admin gửi lên. Giữ mã câu hỏi cũ để thống kê không bị lệch."""
    if not isinstance(data, dict):
        raise SurveyError("Bộ câu hỏi không hợp lệ.")
    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        raise SurveyError("Cần ít nhất một câu hỏi.")
    if len(questions) > MAX_QUESTIONS:
        raise SurveyError(f"Tối đa {MAX_QUESTIONS} câu hỏi.")
    out, ids = [], set()
    for i, q in enumerate(questions, 1):
        if not isinstance(q, dict) or q.get("type") not in TYPES:
            raise SurveyError(f"Câu {i}: loại câu hỏi không hợp lệ.")
        kind = q["type"]
        text = _line(q.get("text"), 500, f"Câu {i}")
        if not text:
            raise SurveyError(f"Câu {i}: chưa có nội dung câu hỏi.")
        qid = str(q.get("id") or "")
        while not re.fullmatch(r"[a-z0-9_]{1,16}", qid) or qid in ids:
            qid = "q" + secrets.token_hex(3)
        ids.add(qid)
        item = {"id": qid, "type": kind, "text": text, "required": bool(q.get("required", True))}
        if kind == "grid":
            try:
                points = int(q.get("points", 5))
            except (TypeError, ValueError):
                points = 0
            if not 2 <= points <= 10:
                raise SurveyError(f"Câu {i}: thang điểm từ 2 đến 10.")
            item.update(rows=_items(q.get("rows"), f"Câu {i}: tiêu chí", 1), points=points,
                        low=_line(q.get("low"), 60, f"Câu {i}: nhãn điểm thấp nhất"),
                        high=_line(q.get("high"), 60, f"Câu {i}: nhãn điểm cao nhất"))
        elif kind in ("single", "multi"):
            other = bool(q.get("other"))
            item.update(options=_items(q.get("options"), f"Câu {i}: lựa chọn", 1 if other else 2, OTHER if other else ""),
                        other=other)
        else:
            item["long"] = bool(q.get("long", True))
        out.append(item)
    return {"title": _line(data.get("title"), 200, "Tiêu đề") or "Khảo sát",
            "intro": _para(data.get("intro"), 3000, "Lời mở đầu"), "thanks": _para(data.get("thanks"), 3000, "Lời cảm ơn"),
            "questions": out}


def _key(event_id: int) -> str:
    return f"survey.{event_id}"


def load_config(event_id: int) -> tuple[dict, bool]:
    """(bộ câu hỏi, đã soạn riêng cho sự kiện chưa). Chưa soạn thì là bản mặc định."""
    with database.SessionLocal() as db:
        row = db.get(AppSetting, _key(event_id))
    if row and row.value:
        try:
            data = json.loads(row.value)
            if isinstance(data, dict) and data.get("questions"):
                return data, True
        except ValueError:
            pass
    return copy.deepcopy(DEFAULT), False


def config(event_id: int) -> dict:
    """Bộ câu hỏi đang dùng (đọc nhiều lúc VĐV làm khảo sát nên giữ trong bộ nhớ đệm; không sửa trực tiếp)."""
    return features.CACHE.get(("survey", event_id), lambda: load_config(event_id)[0])


def save_config(event_id: int, data, username: str) -> dict:
    clean = clean_config(data)
    clean.update(updated_at=datetime.now().isoformat(timespec="seconds"), updated_by=username[:64])
    with database.SessionLocal.begin() as db:
        db.merge(AppSetting(key=_key(event_id), value=json.dumps(clean, ensure_ascii=False)))
    features.CACHE.clear()
    return clean


# ---------- Công tắc và trạng thái từng VĐV ----------

def required(event_id: int) -> bool:
    def load():
        with database.SessionLocal() as db:
            row = db.get(EventOption, (event_id, REQUIRED_KEY))
        return bool(row and row.value == "1")
    return features.CACHE.get(("survey.required", event_id), load)


def set_required(event_id: int, on: bool) -> None:
    with database.SessionLocal.begin() as db:
        db.merge(EventOption(event_id=event_id, key=REQUIRED_KEY, value="1" if on else "0"))
    features.CACHE.clear()


def submitted_at(runner_id: int) -> datetime | None:
    with database.SessionLocal() as db:
        return db.scalar(select(RunnerSurvey.submitted_at).where(RunnerSurvey.runner_id == runner_id))


def for_runner(event_id: int, runner_id: int) -> dict:
    """Phần trả cho Không gian Runner / landing."""
    on = required(event_id)
    at = submitted_at(runner_id) if on else None
    return {"required": on, "done": at is not None, "submitted_at": at.isoformat(timespec="minutes") if at else None}


def can_download(event_id: int, runner_id: int) -> bool:
    return not required(event_id) or submitted_at(runner_id) is not None


def done_ids(event_id: int) -> set[int]:
    with database.SessionLocal() as db:
        return set(db.scalars(select(RunnerSurvey.runner_id).where(RunnerSurvey.event_id == event_id)))


def locked_ids(event_id: int) -> set[int]:
    """VĐV chưa được nhận chứng nhận vì giải bắt buộc khảo sát mà chưa gửi."""
    if not required(event_id):
        return set()
    with database.SessionLocal() as db:
        ids = set(db.scalars(select(Runner.id).where(Runner.event_id == event_id)))
    return ids - done_ids(event_id)


# ---------- VĐV gửi ----------

def clean_answers(conf: dict, answers) -> dict:
    """Kiểm tra câu trả lời theo bộ câu hỏi hiện tại. Lựa chọn và tiêu chí gửi lên bằng chữ, lưu bằng chữ."""
    if not isinstance(answers, dict):
        raise SurveyError("Câu trả lời không hợp lệ.")
    stale = " Nếu khảo sát vừa được cập nhật, hãy tải lại trang."
    out = {}
    for i, q in enumerate(conf["questions"], 1):
        raw = answers.get(q["id"])
        raw = raw if isinstance(raw, dict) else {}
        kind, qid = q["type"], q["id"]
        if kind == "grid":
            given = raw.get("rows") if isinstance(raw.get("rows"), dict) else {}
            rows = {}
            for row in q["rows"]:
                value = given.get(row)
                if value is None:
                    continue
                if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= q["points"]:
                    raise SurveyError(f"Câu {i}: điểm không hợp lệ.")
                rows[row] = value
            if q["required"] and len(rows) < len(q["rows"]):
                missing = len(q["rows"]) - len(rows)
                raise SurveyError(f"Câu {i}: còn {missing} tiêu chí chưa chấm điểm." if rows
                                  else f"Câu {i}: hãy chấm điểm từng tiêu chí.")
            if rows:
                out[qid] = {"rows": rows}
        elif kind in ("single", "multi"):
            if kind == "single":
                choice = raw.get("choice")
                given = [choice] if isinstance(choice, str) and choice else []
            else:
                given = [c for c in raw.get("choices") or [] if isinstance(c, str)] if isinstance(raw.get("choices"), list) else []
            for c in given:
                if c not in q["options"] and not (c == OTHER and q.get("other")):
                    raise SurveyError(f"Câu {i}: đáp án không hợp lệ.{stale}")
            picked = [o for o in q["options"] if o in given] + ([OTHER] if OTHER in given and q.get("other") else [])
            if q["required"] and not picked:
                raise SurveyError(f"Câu {i}: hãy chọn một đáp án." if kind == "single"
                                  else f"Câu {i}: hãy chọn ít nhất một đáp án.")
            if not picked:
                continue
            item = {"choice": picked[0]} if kind == "single" else {"choices": picked}
            if OTHER in picked:
                other = _line(raw.get("other"), MAX_OTHER, f"Câu {i}: ý kiến ở mục “{OTHER}”")
                if not other:
                    raise SurveyError(f"Câu {i}: hãy ghi rõ ý kiến ở mục “{OTHER}”.")
                item["other"] = other
            out[qid] = item
        else:
            text = re.sub(r"\n{3,}", "\n\n", str(raw.get("text") or "").replace("\r\n", "\n").strip())
            if len(text) > MAX_TEXT:
                raise SurveyError(f"Câu {i}: tối đa {MAX_TEXT} ký tự.")
            if q["required"] and not text:
                raise SurveyError(f"Câu {i}: hãy nhập câu trả lời.")
            if text:
                out[qid] = {"text": text}
    return out


def submit(event_id: int, runner_id: int, answers) -> datetime:
    """Lưu khảo sát của VĐV (một lần). Trả về lúc gửi."""
    if not required(event_id):
        raise SurveyConflict("Khảo sát chưa mở hoặc đã đóng.")
    clean = clean_answers(config(event_id), answers)
    if submitted_at(runner_id):
        raise SurveyConflict("Bạn đã gửi khảo sát rồi. Cảm ơn bạn!")
    now = datetime.now().replace(microsecond=0)
    try:
        with database.SessionLocal.begin() as db:
            db.add(RunnerSurvey(runner_id=runner_id, event_id=event_id, submitted_at=now,
                                answers=json.dumps(clean, ensure_ascii=False, separators=(",", ":"))))
    except IntegrityError:   # bấm gửi hai lần cùng lúc
        raise SurveyConflict("Bạn đã gửi khảo sát rồi. Cảm ơn bạn!") from None
    return now


# ---------- Kết quả (dashboard) ----------

def _parse(value: str | None) -> dict:
    try:
        data = json.loads(value or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _rows(a: dict) -> dict:
    rows = a.get("rows")
    return {k: v for k, v in rows.items() if isinstance(v, int) and not isinstance(v, bool)} if isinstance(rows, dict) else {}


def _choices(a: dict) -> list[str]:
    if isinstance(a.get("choices"), list):
        return [c for c in a["choices"] if isinstance(c, str)]
    return [a["choice"]] if isinstance(a.get("choice"), str) else []


def _score_stats(text: str, scores: list[int], points: int, old: bool = False) -> dict:
    return {"text": text, "n": len(scores), "avg": round(sum(scores) / len(scores), 2) if scores else None,
            "counts": [scores.count(p) for p in range(1, points + 1)], **({"old": True} if old else {})}


def _distance_key(text: str | None):
    """3km, 6km, 10km... theo số trước; không có số thì xếp sau theo chữ."""
    m = re.search(r"\d+(?:[.,]\d+)?", text or "")
    return (0, float(m.group().replace(",", ".")), text or "") if m else (1, 0.0, text or "")


def by_distance(event_id: int) -> list[dict]:
    """Số VĐV và số đã gửi khảo sát theo từng cự ly (VĐV không ghi cự ly gộp vào dòng distance rỗng)."""
    with database.SessionLocal() as db:
        totals = db.execute(select(Runner.distance, func.count()).where(Runner.event_id == event_id)
                            .group_by(Runner.distance)).all()
        done = db.execute(select(Runner.distance, func.count()).join(RunnerSurvey, RunnerSurvey.runner_id == Runner.id)
                          .where(Runner.event_id == event_id).group_by(Runner.distance)).all()
    merged: dict[str, list[int]] = {}
    for d, c in totals:
        merged.setdefault((d or "").strip(), [0, 0])[0] += c
    for d, c in done:
        merged.setdefault((d or "").strip(), [0, 0])[1] += c
    return [{"distance": d, "total": t, "done": k} for d, (t, k) in sorted(merged.items(), key=lambda x: _distance_key(x[0]))]


def _in_distance(stmt, distance: str):
    return stmt.where(Runner.distance == distance) if distance else stmt


def results(event_id: int, distance: str = "") -> dict:
    """Thống kê từng câu: lưới (điểm trung bình, phân bố từng tiêu chí), chọn một / nhiều (số người mỗi lựa chọn,
    ý kiến "Khác"), tự luận (danh sách câu trả lời, mới nhất trước). `distance` khác rỗng: chỉ tính VĐV cự ly đó."""
    conf = config(event_id)
    with database.SessionLocal() as db:
        total = db.scalar(_in_distance(select(func.count()).select_from(Runner).where(Runner.event_id == event_id),
                                       distance)) or 0
        rows = db.execute(_in_distance(select(RunnerSurvey.answers, RunnerSurvey.submitted_at, Runner.bib, Runner.full_name)
                                       .join(Runner, Runner.id == RunnerSurvey.runner_id)
                                       .where(RunnerSurvey.event_id == event_id), distance)
                          .order_by(RunnerSurvey.submitted_at.desc(), Runner.bib)).all()
    people = [(_parse(a), {"bib": bib, "name": name, "at": at.isoformat(timespec="minutes") if at else None})
              for a, at, bib, name in rows]
    questions = []
    for q in conf["questions"]:
        got = [(a[q["id"]], who) for a, who in people if isinstance(a.get(q["id"]), dict)]
        item = {"id": q["id"], "type": q["type"], "text": q["text"], "required": q["required"], "n": len(got)}
        if q["type"] == "grid":
            points = q["points"]
            stats = [_score_stats(row, [v for a, _ in got if 1 <= (v := _rows(a).get(row, 0)) <= points], points)
                     for row in q["rows"]]
            old: dict[str, list[int]] = {}
            for a, _ in got:
                for row, v in _rows(a).items():
                    if row not in q["rows"] and 1 <= v <= points:
                        old.setdefault(row, []).append(v)
            stats += [_score_stats(row, scores, points, old=True) for row, scores in old.items()]
            item.update(points=points, low=q.get("low", ""), high=q.get("high", ""), rows=stats)
        elif q["type"] in ("single", "multi"):
            counts = {o: 0 for o in q["options"]}
            if q.get("other"):
                counts[OTHER] = 0
            old_counts: dict[str, int] = {}
            others = []
            for a, who in got:
                for c in _choices(a):
                    if c in counts:
                        counts[c] += 1
                    else:
                        old_counts[c] = old_counts.get(c, 0) + 1
                if isinstance(a.get("other"), str) and a["other"]:
                    others.append({**who, "text": a["other"]})
            item.update(options=[{"text": o, "count": c} for o, c in counts.items()]
                        + [{"text": o, "count": c, "old": True} for o, c in old_counts.items()],
                        others=others[:LIST_LIMIT], others_total=len(others))
        else:
            texts = [{**who, "text": a["text"]} for a, who in got if isinstance(a.get("text"), str) and a["text"]]
            item.update(answers=texts[:LIST_LIMIT], answers_total=len(texts))
        questions.append(item)
    return {"done": len(rows), "total": total, "distance": distance, "questions": questions}


def _cell(value) -> str:
    """Ô CSV an toàn khi mở bằng Excel: chữ VĐV tự gõ bắt đầu bằng = + - @ thì thêm dấu ' (không chạy công thức)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_csv(event_id: int, distance: str = "") -> tuple[bytes, int]:
    """CSV (UTF-8 có BOM cho Excel): mỗi VĐV đã gửi một dòng; lưới chấm điểm tách mỗi tiêu chí một cột."""
    conf = config(event_id)
    with database.SessionLocal() as db:
        rows = db.execute(_in_distance(select(RunnerSurvey.answers, RunnerSurvey.submitted_at, Runner.bib, Runner.full_name,
                                              Runner.distance, RunnerProfile.email)
                                       .join(Runner, Runner.id == RunnerSurvey.runner_id)
                                       .outerjoin(RunnerProfile, RunnerProfile.runner_id == Runner.id)
                                       .where(RunnerSurvey.event_id == event_id), distance)
                          .order_by(Runner.bib)).all()
    header = ["Số BIB", "Họ tên", "Cự ly", "Email", "Gửi lúc"]
    getters = []
    for i, q in enumerate(conf["questions"], 1):
        qid = q["id"]
        if q["type"] == "grid":
            for row in q["rows"]:
                header.append(f"Câu {i} · {row}")
                getters.append(lambda a, qid=qid, row=row: _rows(a.get(qid) or {}).get(row, ""))
        elif q["type"] in ("single", "multi"):
            header.append(f"Câu {i}. {q['text']}")
            getters.append(lambda a, qid=qid: "; ".join(_choices(a.get(qid) or {})))
            if q.get("other"):
                header.append(f"Câu {i} · {OTHER} (ghi rõ)")
                getters.append(lambda a, qid=qid: (a.get(qid) or {}).get("other", ""))
        else:
            header.append(f"Câu {i}. {q['text']}")
            getters.append(lambda a, qid=qid: (a.get(qid) or {}).get("text", ""))
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for answers, at, bib, name, distance, email in rows:
        a = _parse(answers)
        writer.writerow([bib, _cell(name), distance or "", (email or "").strip(),
                         at.isoformat(sep=" ", timespec="minutes") if at else ""]
                        + [_cell(get(a)) for get in getters])
    return buf.getvalue().encode("utf-8-sig"), len(rows)


# ---------- Từng VĐV (dashboard) ----------

def _bib_key(bib: str):
    return (len(bib), bib)


def runner_list(event_id: int, status: str = "all", q: str = "", distance: str = "", page: int = 1) -> dict:
    """VĐV kèm trạng thái khảo sát. status: all / done (đã gửi) / none (chưa gửi). Tìm theo BIB hoặc tên (không phân
    biệt dấu). Đã gửi xếp trước, mới nhất trước; chưa gửi theo BIB."""
    from . import runners, vision   # tránh vòng import; vision chỉ dùng hàm chuẩn hoá BIB
    stmt = (select(Runner.bib, Runner.full_name, Runner.bib_name, Runner.distance, Runner.certificate_token,
                   RunnerSurvey.submitted_at)
            .outerjoin(RunnerSurvey, RunnerSurvey.runner_id == Runner.id)
            .where(Runner.event_id == event_id))
    stmt = _in_distance(stmt, distance)
    if status == "done":
        stmt = stmt.where(RunnerSurvey.runner_id.is_not(None))
    elif status == "none":
        stmt = stmt.where(RunnerSurvey.runner_id.is_(None))
    with database.SessionLocal() as db:
        rows = db.execute(stmt).all()
    q = q.strip()[:100]
    if q:
        bib, folded = vision.normalize_bib(q), runners.fold_name(q)
        rows = [r for r in rows if r.bib == bib or (folded and (folded in runners.fold_name(r.full_name)
                                                                 or folded in runners.fold_name(r.bib_name or "")))]
    rows.sort(key=lambda r: (r.submitted_at is None, -(r.submitted_at.timestamp()) if r.submitted_at else 0,
                             _bib_key(r.bib)))
    pages = max(1, -(-len(rows) // PAGE_SIZE))
    page = min(max(page, 1), pages)
    on = required(event_id)
    items = [{"bib": r.bib, "full_name": r.full_name, "bib_name": r.bib_name or "", "distance": r.distance or "",
              "submitted_at": r.submitted_at.isoformat(timespec="minutes") if r.submitted_at else None,
              "certificate": "none" if not r.certificate_token else "locked" if on and not r.submitted_at else "open"}
             for r in rows[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]]
    return {"results": items, "total": len(rows), "page": page, "pages": pages}


def answer_sheet(event_id: int, runner_id: int) -> dict | None:
    """Phiếu trả lời của một VĐV theo bộ câu hỏi hiện tại (dashboard và chính VĐV xem lại). None: chưa gửi.
    Tiêu chí / lựa chọn đã đổi chữ vẫn hiện (đánh dấu cũ); câu đã xoá khỏi bộ câu hỏi chỉ đếm số lượng."""
    with database.SessionLocal() as db:
        row = db.get(RunnerSurvey, runner_id)
    if not row or row.event_id != event_id:
        return None
    a = _parse(row.answers)
    conf = config(event_id)
    items = []
    for i, q in enumerate(conf["questions"], 1):
        got = a.get(q["id"]) if isinstance(a.get(q["id"]), dict) else {}
        item = {"n": i, "type": q["type"], "text": q["text"]}
        if q["type"] == "grid":
            scores = _rows(got)
            item.update(points=q["points"], low=q.get("low", ""), high=q.get("high", ""),
                        rows=[{"text": r, "score": scores.get(r)} for r in q["rows"]]
                        + [{"text": r, "score": v, "old": True} for r, v in scores.items() if r not in q["rows"]])
            item["empty"] = not scores
        elif q["type"] in ("single", "multi"):
            choices = _choices(got)
            other = got.get("other") if isinstance(got.get("other"), str) else ""
            known = set(q["options"]) | ({OTHER} if q.get("other") else set())
            item.update(choices=[{"text": c, **({} if c in known else {"old": True})} for c in choices], other=other)
            item["empty"] = not choices
        else:
            text = got.get("text") if isinstance(got.get("text"), str) else ""
            item.update(answer=text, empty=not text)
        items.append(item)
    removed = sum(1 for k in a if k not in {q["id"] for q in conf["questions"]})
    return {"submitted_at": row.submitted_at.isoformat(timespec="minutes") if row.submitted_at else None,
            "questions": items, "removed": removed}


def reset(event_id: int, runner_id: int) -> bool:
    """Cho VĐV làm lại: xoá câu trả lời. Giải đang bắt buộc khảo sát thì chứng nhận khoá lại đến khi gửi lại."""
    with database.SessionLocal.begin() as db:
        row = db.get(RunnerSurvey, runner_id)
        if not row or row.event_id != event_id:
            return False
        db.delete(row)
    return True
