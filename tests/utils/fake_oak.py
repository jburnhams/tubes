"""A stand-in for Oak's open API (oak.py): one programme of maths with a unit of lessons, answered by replacing oak's three HTTP
clients, so nothing is asked of the network. Use through the `fake_oak` fixture (tests/conftest.py)."""

import json

from strata_python.http import Reply

PROGRAMME = "maths-primary-year-1"


class FakeOak:
    def __init__(self):
        self.lessons = {"counting-to-ten": "Counting to ten", "one-more": "One more", "no-video": "No video"}
        self.calls: list[str] = []

    def answer(self, path: str) -> object:
        if path == f"programmes/{PROGRAMME}":
            return dict(subjectTitle="Maths", yearTitle="1")
        if path == f"programmes/{PROGRAMME}/units":
            return [dict(unitSlug="numbers", unitTitle="Numbers to 10", unitOrder=2)]
        if path == "units/numbers/summary":
            return dict(
                unitLessons=[
                    dict(lessonSlug=s, lessonTitle=t, lessonOrder=n, state="published")
                    for n, (s, t) in enumerate(self.lessons.items(), 1)
                ]
                + [dict(lessonSlug="later", lessonTitle="Later", lessonOrder=9, state="new")]
            )
        _, slug, what, *_ = path.split("/")
        if what == "summary":
            return dict(
                canonicalUrl=f"https://www.example.org/lessons/{slug}",
                pupilLessonOutcome="I can count.",
                keyLearningPoints=[dict(keyLearningPoint="Numbers have an order.")],
                lessonKeywords=[dict(keyword="count", description="Say the numbers.")],
            )
        if what == "quiz":
            choices = [
                dict(type="text", content="2", distractor=False),
                dict(type="text", content="5", distractor=True),
            ]
            order = [dict(type="text", content="b", order=2), dict(type="text", content="a", order=1)]
            pairs = [dict(matchOption=dict(type="text", content="one"), correctChoice=dict(type="image"))]
            return dict(
                starterQuiz=[dict(question="1 and {{}}", questionType="multiple-choice", answers=choices)],
                exitQuiz=[
                    dict(question="Order", questionType="order", answers=order),
                    dict(question="Match", questionType="match", answers=pairs),
                ],
            )
        if what == "assets":
            return dict(assets=[dict(type="worksheet")], attribution=["Pictures by somebody"])
        if what == "transcript":
            return dict(vtt="WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nHello\n")
        raise AssertionError(path)

    def request(self, method: str, url: str, **kw: object) -> Reply:
        path = url.split("/api/v1/", 1)[-1]
        self.calls.append(path)
        return Reply(url, 200, json.dumps(self.answer(path)).encode())

    def redirect(self, method: str, url: str, **kw: object) -> Reply:
        path = url.split("/api/v1/", 1)[-1]
        self.calls.append(path)
        _, slug, _, kind = path.split("/")
        if slug == "no-video":
            return Reply(url, 404)
        return Reply(url, 302, headers=dict(location=f"https://files.example.org/{slug}/{kind}.pdf?signed=1"))

    def download(self, method: str, url: str, **kw: object) -> Reply:
        return Reply(url, 200, b"%PDF-1.4")
