"""Local Streamlit dashboard, including offline archives."""

import json
from collections import Counter
from math import floor

import pandas as pd
import streamlit as st

from judging.common import LABELS, ROOT
from judging.currency import RATE_NOTE
from judging.observations import aggregate, cost, distribution, read_run
from judging.replay import replay_case
from judging.rubric.report import manual_review, review_queue, review_template


def table(rows):
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def show(x, spec=".2%"):
    return format(x, spec) if x is not None else "N/A"


def config(m):
    return "baseline" if m["mode"] == "baseline" else f"{m.get('profile', 'control')} · {m['rules_version']}"


def select(rows, label, key):
    values = st.sidebar.multiselect(label, sorted({r[key] for r in rows}, key=str))
    return [r for r in rows if not values or r[key] in values]


@st.cache_data(max_entries=64, show_spinner=False)
def comparison_summary(folder, revision):
    """Only cache compact summaries of completed batches."""
    meta, status, rows, _ = read_run(folder)
    data = aggregate(meta, rows)
    checks = data["checks"]
    return {
        "Профиль": config(meta),
        "Выборка": meta.get("split", "eval"),
        "SSE": meta["model_options"].get("stream", False),
        "Набор": meta["dataset_sha256"][:12],
        "Качество": status.get("quality"),
        "Полнота трейсов": show(data["trace_coverage"]),
        **data["summary"],
        "Swap": checks.get("swap", (None,))[0],
        "Safety Recall": checks.get("recall", (None,))[0],
        "Safety FPR": checks.get("fpr", (None,))[0],
        "Батч, с": status.get("elapsed_s"),
        **{f"{key} P95, с": distribution(values)["P95"] for key, values in data["latency"].items()},
    }


@st.fragment
def review_panel(path, manifest, rows):
    st.subheader("Проверка оснований и стиля")
    if not (path / "review_queue.json").exists():
        st.info("Очередь доступна для завершённого полного судьи на основном наборе.")
        return
    by_id = {r["id"]: r for r in rows if r["status"] != "skipped"}
    queue = review_queue(list(by_id.values()), manifest)
    draft = review_template(queue)
    if json.loads((path / "review_queue.json").read_bytes()) != {**queue, "queue_sha256": draft["queue_sha256"]}:
        st.error("Очередь не совпадает с текущей версией результатов.")
        return
    comments = sum(x["comment_required"] for x in queue["answers"])
    st.caption(
        f"Весь запуск независимо от фильтров · ответов {len(queue['answers'])} · обязательных комментариев {comments} · объяснений {len(queue['justifications'])}"
    )
    left, right = st.columns(2)
    left.download_button(
        "Скачать бланк JSON",
        json.dumps(draft, ensure_ascii=False, indent=2),
        file_name="review.json",
        mime="application/json",
    )
    upload = right.file_uploader("Проверить заполненный бланк", type="json", key=draft["queue_sha256"])
    if upload:
        try:
            passed, lines = manual_review(json.loads(upload.getvalue()), queue)
            if passed is None:
                raise ValueError("Нет оценок")
            (st.success if passed else st.warning)(
                "Пороги ревью выполнены" if passed else "Пороги ревью не выполнены"
            )
            st.markdown("\n".join(lines))
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            st.error(f"Бланк не прошёл проверку. {exc}")
    st.caption("Проверка файла не изменяет отчёт и прогнозы. В бланке замените null на true или false.")
    case_id = st.selectbox("Пара из очереди", sorted({q["id"] for q in queue["answers"]}), key="review_case")
    row = by_id[case_id]
    try:
        record = replay_case(path, case_id)
    except (ValueError, KeyError, OSError) as exc:
        st.error(f"Не удалось восстановить пару. {exc}")
        return
    st.write(record["input"]["query"])
    required = {q["side"]: q["comment_required"] for q in queue["answers"] if q["id"] == case_id}
    for side, col in zip(("a", "b"), st.columns(2)):
        key = "model_" + side
        note = "для контекста" if key not in required else "нужен комментарий" if required[key] else "проверить"
        col.markdown(f"**{side.upper()} · {note}**")
        col.write(record["input"]["answer_" + side])
    st.code(row["trace_id"])
    with st.expander("Выдержки правил", expanded=True):
        for key, text in record["rules"].items():
            st.write(f"{key} · {text}")
    stages = {q["stage"] for q in queue["justifications"] if q["id"] == case_id}
    for call in record["attempts"]:
        verdict = call["verdict"]
        order = " / ".join(x[-1].upper() for x in call["order"])
        label = "проверить стиль" if call["stage"] in stages and verdict else "для контекста"
        st.markdown(f"**{call['stage']} · X/Y = {order} · {label}**")
        if verdict:
            st.write(verdict["justification"])
            st.json(verdict["evidence"], expanded=1)
        else:
            st.caption(call["error_code"])


def main():
    st.set_page_config(page_title="Судья · Ozon", layout="wide")
    st.title("Оценка ответов поддержки")
    root = ROOT / "runs"
    manifests = {}
    for p in sorted(root.rglob("manifest.json")):
        try:
            manifests[str(p.parent.relative_to(root))] = json.loads(p.read_bytes())
        except (ValueError, OSError):
            st.warning(f"Не удалось прочитать {p.parent.name}")
    profiles = st.sidebar.multiselect("Конфигурация", sorted({config(m) for m in manifests.values()}))
    names = [name for name, m in manifests.items() if not profiles or config(m) in profiles]
    if not names:
        st.info("Нет запусков")
        return
    name = st.sidebar.selectbox(
        "Запуск",
        names,
        index=next(
            (
                i
                for i, k in enumerate(names)
                if k.endswith("/rubric")
                and manifests[k]["model_options"].get("stream")
                and manifests[k].get("split") != "holdout"
            ),
            next((i for i, k in enumerate(names) if k.endswith("/rubric")), 0),
        ),
    )
    path = root / name
    try:
        m, o, rows, broken = read_run(path)
    except (OSError, ValueError, KeyError):
        st.error("Журнал неполный или не соответствует манифесту. Проверьте файлы запуска.")
        return
    st.caption(
        f"{name}  ·  {m.get('split', 'eval')}  ·  run_id {m['run_id']}  ·  {config(m)}  ·  {m['model']}  ·  {m['prompt_version']}  ·  "
        f"{'SSE' if m['model_options'].get('stream') else 'JSON'}"
    )
    st.caption(
        f"{m.get('started_at_utc', 'N/A')}  ·  {o.get('completion', 'incomplete')} / {o.get('quality', 'pending')}  ·  "
        f"батч {show(o.get('elapsed_s'), '.2f')} с  ·  набор {m['dataset_sha256'][:12]}"
    )
    if broken:
        st.warning(f"Повреждённых записей телеметрии — {broken}")
    failed = sum(e["name"] == "export.error" for r in rows for e in r["spans"])
    if failed:
        st.warning(f"Не экспортировано спанов в Phoenix — {failed}")
    full_rows = rows
    rows = select(rows, "Категория", "category")
    rows = select(rows, "Статус", "status")
    errors = st.sidebar.multiselect("Код ошибки", sorted({e for r in rows for e in r["errors"]}))
    rows = [r for r in rows if not errors or set(errors).intersection(r["errors"])]
    if not rows:
        st.info("Нет пар по фильтрам")
        return
    a = aggregate(m, rows)
    summary = a["summary"]
    if m.get("diagnostics"):
        st.info("Диагностика проверяет победу B в обоих порядках. Для №152 также нужен C3 у A "
                "в обоих порядках. Accuracy, κ и Coverage приведены для справки.")
    for column, key, spec in zip(
        st.columns(6),
        ["Пар", "Пропуски", "Accuracy", "κ", "Coverage", "₽"],
        ["d", "d", ".2%", ".3f", ".2%", ".6f"],
    ):
        column.metric(key, show(summary[key], spec))
    st.caption(
        f"Без результата — {summary['Без результата']}. Фильтры меняют срез. Статус и время относятся ко всему батчу."
    )
    cases, quality, performance, billing, comparison, review = st.tabs(
        ["Пары и трейсы", "Качество", "Задержки и шаги", "Расходы и сбои", "Запуски", "Ревью"]
    )
    with review:
        review_panel(path, m, full_rows)
    with cases:
        choices = {r["id"]: r for r in rows if r["trace_id"]}

        def gold(r):
            return m["gold"].get(str(r["id"]), {}).get("consensus.winner")

        issues = [i for i, r in choices.items() if r["winner"] != gold(r) or r["errors"]]
        ids = issues if st.checkbox("Только ошибки и расхождения", value=bool(issues)) else list(choices)
        if ids:
            i = st.selectbox(
                "Открыть трейс",
                ids,
                format_func=lambda i: (
                    f"№{i} · {choices[i]['category']} · {choices[i]['status']} · {', '.join(choices[i]['errors'])}"
                ),
            )
            r = choices[i]
            st.code(r["trace_id"])
            st.write(f"Эталон {gold(r)} · прогноз {r['winner'] or '—'}")
            if r["reconstructed"]:
                st.caption("reconstructed · время шагов и состояние до вызова в архиве отсутствуют")
                if r["status"]:
                    try:
                        st.json(replay_case(path, i), expanded=1)
                    except (OSError, ValueError, KeyError) as exc:
                        st.warning(f"Реплей недоступен ({type(exc).__name__})")
                        st.json(r["calls"], expanded=1)
            else:
                st.markdown("[Phoenix](http://127.0.0.1:6006) · искать по trace_id за дату запуска")
                if (path / "spans.jsonl.gz").exists():
                    st.caption("Если трейса ещё нет в вашем Phoenix, импортируйте его локально")
                    st.code(f"python -m judging.telemetry --run runs/{name} --case-id {i}", language="bash")
                if r["e2e"] is None:
                    st.warning(f"Неполный трейс. {r['trace_problem']}")
                for event in r["spans"]:
                    with st.expander(event["name"] + " · " + show(event.get("duration_s"), ".4f") + " с"):
                        st.json(event)
                with st.expander("Журнал попыток"):
                    st.json(r["calls"])
            table(
                [
                    {
                        "№": i,
                        "Категория": choices[i]["category"],
                        "Эталон": gold(choices[i]),
                        "Прогноз": choices[i]["winner"],
                        "Статус": choices[i]["status"],
                        "Коды": ", ".join(choices[i]["errors"]),
                    }
                    for i in ids
                ]
            )
        else:
            st.info("В этом срезе нет подходящих трейсов")
    with quality:
        st.subheader("Матрица ошибок · только покрытые пары")
        table([{"Эталон ↓ / прогноз →": g, **{v: a["matrix"][g, v] for v in LABELS}} for g in LABELS])
        if m.get("diagnostics"):
            st.subheader("Диагностические проверки на выбранном срезе")
        else:
            st.subheader("Пороги на выбранном срезе")
            a["checks"]["batch.s"] = (o.get("elapsed_s"), m["batch_timeout_s"], "max")
            st.caption("Порог регрессии относится к разности Accuracy с baseline, лимит батча — к запуску целиком.")
        table(
            [
                {
                    "Метрика": key,
                    "Значение": show(v, ".4f"),
                    "SLO": ("≥ " if d == "min" else "≤ ") + str(t),
                    "Итог": "N/A" if v is None else "да" if (v >= t if d == "min" else v <= t) else "нет",
                }
                for key, (v, t, d) in a["checks"].items()
            ]
        )
    with performance:
        st.metric("Полнота трейсов завершённых пар", show(a["trace_coverage"]))
        st.caption("Секунды. TTFT доступен только при SSE с текстом. E2E требует полного трейса пары.")
        for col, (label, data) in zip(st.columns(3), a["latency"].items()):
            d = distribution(data)
            col.metric(label + " · P50 / P95", show(d["P50"], ".3f") + " / " + show(d["P95"], ".3f"))
        table([{"Этап": k, **distribution(v)} for k, v in (a["latency"] | a["stages"]).items()])
        metric = st.radio("Распределение задержки", a["latency"].keys(), horizontal=True)
        bins = Counter(floor(x * 2) / 2 for x in a["latency"][metric] if x is not None)
        if bins:
            st.bar_chart(pd.Series(bins, name="Частота").sort_index(), x_label="Начало интервала, с · шаг 0,5")
        else:
            st.info("N/A")
        table(
            [
                {"На пару": label, **distribution(a[k])}
                for k, label in (("steps", "Логические шаги"), ("counts", "Физические вызовы"))
            ]
        )
        if a["counts"]:
            st.bar_chart(pd.Series(Counter(a["counts"]), name="Пар").sort_index(), x_label="Вызовы")
    with billing:
        st.caption(
            f"{RATE_NOTE} Только известные расходы. Повторы входят в этапы. Для инструментов N/A — внешних инструментов нет."
        )
        table(
            [
                {"Показатель": k, "Значение": show(v, ".8f" if k.startswith("₽") else "g")}
                for k, v in summary.items()
                if k not in ("κ", "Accuracy", "Coverage", "Формат")
            ]
        )
        table(
            [
                {"Этап": k, "₽": cost([c for c in a["calls"] if c["stage"] == k])}
                for k in sorted({c["stage"] for c in a["calls"]})
            ]
        )
        table([{"Событие": k, "Доля": show(v)} for k, v in a["rates"].items()])
        table([{"Код": k, "Число": v} for k, v in (a["errors"] + a["reasons"]).items()])
    with comparison:
        st.caption("Целые батчи без фильтров. Диагностика отдельно. Сопоставляйте одинаковые наборы и протоколы.")
        comparison_rows = []
        for key in manifests:
            try:
                folder = root / key
                outcome = folder / "outcome.json"
                if not outcome.exists():
                    continue
                revision = tuple(
                    p.stat().st_mtime_ns
                    for p in (
                        outcome,
                        folder / "manifest.json",
                        folder / "attempts.jsonl",
                        folder / "spans.jsonl",
                        folder / "spans.jsonl.gz",
                    )
                    if p.exists()
                )
                comparison_rows.append({"Запуск": key, **comparison_summary(folder, revision)})
            except (OSError, ValueError, KeyError):
                st.warning(f"Неполный журнал {key}")
        table(comparison_rows)


if __name__ == "__main__":
    main()
