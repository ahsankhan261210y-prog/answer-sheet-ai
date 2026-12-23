import json, os, sys, tempfile
import streamlit as st

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend"))

# On Streamlit Cloud the key comes from Secrets; locally it comes from backend/.env
try:
    for k in ("GEMINI_API_KEY", "GEMINI_MODEL"):
        if k in st.secrets:
            os.environ[k] = st.secrets[k]
except FileNotFoundError:
    pass

import database as db
from ocr import extract_text
from grader import grade

db.init_db()
st.set_page_config(page_title="AI Answer Sheet Checker", page_icon="📝")
st.title("AI Answer Sheet Checker")
tab1, tab2, tab3 = st.tabs(["Create Exam", "Upload Sheet", "Results / Recheck"])


def query(sql, args=()):
    c = db.conn()
    with c:
        rows = [db.row(r) for r in c.execute(sql, args)]
    c.close()
    return rows


def breakdown(result):
    for r in result["results"]:
        st.write(f"**Question {r['q_no']}: {r['awarded']} / {r['max']}** — {r.get('feedback', '')}")


with tab1:
    title = st.text_input("Exam name")
    raw = st.text_area("Questions (one per line: Question | Correct answer | Marks)", height=180)
    if st.button("Save Exam"):
        try:
            qs = []
            for line in filter(str.strip, raw.splitlines()):
                q, a, m = [p.strip() for p in line.split("|")]
                if not q or not a:
                    raise ValueError
                qs.append({"q": q, "answer": a, "marks": float(m)})
            if not title.strip() or not qs:
                raise ValueError
            query("INSERT INTO exams(title, questions) VALUES(?,?)", (title.strip(), json.dumps(qs)))
            st.success("Exam saved.")
        except ValueError:
            st.error("Enter an exam name and use: Question | Correct answer | Marks")

with tab2:
    exams = {e["id"]: e for e in query("SELECT * FROM exams ORDER BY id DESC")}
    if not exams:
        st.info("Create an exam first.")
    else:
        eid = st.selectbox("Exam", list(exams), format_func=lambda i: exams[i]["title"])
        name = st.text_input("Student name")
        up = st.file_uploader("Answer sheet photo", type=["jpg", "jpeg", "png"])
        if st.button("Check Now"):
            if not name.strip() or not up:
                st.error("Student name and file are required.")
            else:
                path = None
                try:
                    with st.spinner("Checking the sheet…"):
                        with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(up.name)[1]) as f:
                            f.write(up.getvalue())
                            path = f.name
                        text = extract_text(path)
                        res = grade(exams[eid]["questions"], text)
                    query("INSERT INTO submissions(exam_id, student_name, extracted_text, result, total, max_total)"
                          " VALUES(?,?,?,?,?,?)",
                          (eid, name.strip(), text, json.dumps(res), res["total"], res["max_total"]))
                    st.success(f"Total: {res['total']} / {res['max_total']}")
                    breakdown(res)
                except Exception as ex:
                    st.error(f"Checking failed: {ex}")
                finally:
                    if path:
                        os.remove(path)

with tab3:
    subs = query("SELECT s.*, e.title AS exam_title, e.questions FROM submissions s "
                 "JOIN exams e ON e.id = s.exam_id ORDER BY s.id DESC")
    if not subs:
        st.info("No sheets submitted yet.")
    for s in subs:
        with st.expander(f"{s['student_name']} — {s['exam_title']} — {s['total']} / {s['max_total']} ({s['status']})"):
            breakdown(s["result"])
            reason = st.text_input("Reason for recheck", key=f"r{s['id']}")
            if st.button("Request recheck", key=f"b{s['id']}"):
                if not reason.strip():
                    st.error("Enter a reason first.")
                else:
                    try:
                        new = grade(s["questions"], s["extracted_text"], reason)
                        query("INSERT INTO rechecks(submission_id, reason, old_total, new_total, result) VALUES(?,?,?,?,?)",
                              (s["id"], reason, s["total"], new["total"], json.dumps(new)))
                        query("UPDATE submissions SET result=?, total=?, status='rechecked' WHERE id=?",
                              (json.dumps(new), new["total"], s["id"]))
                        st.rerun()
                    except Exception as ex:
                        st.error(f"Recheck failed: {ex}")
            marks = st.number_input("Teacher marks", 0.0, float(s["max_total"]),
                                    min(float(s["total"]), float(s["max_total"])), 0.5, key=f"n{s['id']}")
            if st.button("Teacher override", key=f"o{s['id']}"):
                query("UPDATE submissions SET total=?, status='teacher_override' WHERE id=?", (marks, s["id"]))
                st.rerun()
