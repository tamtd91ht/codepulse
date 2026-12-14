"""Review on request: repos, people, branches, recent commits and queuing (docs/specs/17)."""

from typing import Any

import httpx
import respx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Account, AuditLog, BusinessProject, Commit, Review
from tests.api.conftest import FakeQueue, World, grant
from tests.collector.fake_gitlab import API, fixture, mount

A = "a" * 40  # an.nguyen@company.vn, plain commit
B = "b" * 40  # Binh.Personal@gmail.com, plain commit (world.binh_review covers it: failed)
C = "c" * 40  # merge commit
D = "d" * 40  # unmapped noreply author


def link_accounts(session: Session, world: World) -> None:
    session.add_all(
        [
            Account(kind="git_email", external_key="an.nguyen@company.vn", user_id=world.an.id),
            Account(
                kind="git_email", external_key="binh.personal@gmail.com", user_id=world.binh.id
            ),
        ]
    )
    session.flush()


def gitlab(router: respx.MockRouter) -> None:
    """Branches + single commits on top of the shared fake (commits.json for the branch)."""
    router.route(host="testserver").pass_through()
    router.get(f"{API}/projects/1001/repository/branches").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "name": "main",
                    "default": True,
                    "commit": {"committed_date": "2026-10-03T10:00:00Z"},
                },
                {
                    "name": "feat/x",
                    "default": False,
                    "commit": {"committed_date": "2026-10-04T10:00:00Z"},
                },
            ],
        )
    )
    by_sha = {c["id"]: c for c in fixture("commits.json")}
    router.get(
        url__regex=rf"{API}/projects/1001/repository/commits/(?P<sha>[0-9a-f]+)(\?.*)?$"
    ).mock(side_effect=lambda r, sha: _by_prefix(by_sha, sha))
    mount(router)


def _by_prefix(by_sha: dict[str, Any], sha: str) -> httpx.Response:
    """GitLab answers a full sha or a unique prefix of one; none or several is a 404."""
    found = [c for key, c in by_sha.items() if key.startswith(sha)]
    if len(found) != 1:
        return httpx.Response(404, json={"message": "404 Commit Not Found"})
    return httpx.Response(200, json=found[0])


def test_repos_people_and_branches_follow_the_callers_scope(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    bp = BusinessProject(name="OmiCRM")
    db_session.add(bp)
    db_session.flush()
    world.project.business_project_id = bp.id
    grant(db_session, world.an, bp.id)  # An sees the dự án the repo moved to
    repos = client.get("/api/v1/repos", headers=as_user(world.an)).json()
    assert [(r["path_with_namespace"], r["business_project"]) for r in repos] == [
        ("demo/p", "OmiCRM")
    ]

    assert [p["id"] for p in client.get("/api/v1/people", headers=as_user(world.an)).json()] == [
        world.an.id
    ]
    # Viewing (filters of review lists): a lead still sees the people they lead.
    lead_people = {
        p["id"] for p in client.get("/api/v1/people", headers=as_user(world.lead)).json()
    }
    assert lead_people == {world.lead.id, world.an.id, world.binh.id}
    # Asking for reviews (2026-11-02): leading a team gives no review right.
    review_people = client.get(
        "/api/v1/people", params={"for": "review"}, headers=as_user(world.lead)
    ).json()
    assert [p["id"] for p in review_people] == [world.lead.id]
    # A manager of the dự án: themself first, then the people granted it.
    grant(db_session, world.manager, bp.id, "manage")
    manager_people = [
        p["id"]
        for p in client.get(
            "/api/v1/people", params={"for": "review"}, headers=as_user(world.manager)
        ).json()
    ]
    assert manager_people[0] == world.manager.id and set(manager_people) == {
        world.manager.id,
        world.an.id,
    }
    assert len(client.get("/api/v1/people", headers=as_user(world.admin)).json()) == 6

    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        branches = client.get(
            f"/api/v1/repos/{world.project.id}/branches", headers=as_user(world.an)
        ).json()
    assert [b["name"] for b in branches] == ["main", "feat/x"] and branches[0]["default"] is True


def test_recent_commits_show_review_state_and_hide_strangers(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    link_accounts(db_session, world)
    path = f"/api/v1/repos/{world.project.id}/commits"
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        as_an = client.get(path, params={"ref": "main"}, headers=as_user(world.an)).json()
        plain_lead = client.get(path, params={"ref": "main"}, headers=as_user(world.lead)).json()
        grant(db_session, world.lead, world.project.business_project_id, "manage")
        as_lead = client.get(path, params={"ref": "main"}, headers=as_user(world.lead)).json()
        only_binh = client.get(
            path, params={"ref": "main", "user_id": world.binh.id}, headers=as_user(world.lead)
        ).json()
        as_admin = client.get(path, params={"ref": "main"}, headers=as_user(world.admin)).json()
        forbidden = client.get(
            path, params={"ref": "main", "user_id": world.binh.id}, headers=as_user(world.an)
        ).json()

    # A member sees only their own commits (the merge one included, but not reviewable).
    assert [c["sha"] for c in as_an["commits"]] == [A, C] and as_an["hidden"] == 2
    a, c = as_an["commits"]
    assert a["reviewable"] is True and a["user_name"] == "An" and a["additions"] == 30
    assert (c["is_merge"], c["reviewable"], c["reason"]) == (True, False, "merge commit")
    # A team lead without the manage grant has no commit of their own here: all hidden.
    assert plain_lead["commits"] == [] and plain_lead["hidden"] == 4
    # A manager sees everyone and the unmapped author; binh's commit has a failed review.
    by_sha = {c["sha"]: c for c in as_lead["commits"]}
    assert set(by_sha) == {A, B, C, D} and as_lead["hidden"] == 0
    assert (by_sha[B]["review_status"], by_sha[B]["reviewable"]) == ("failed", True)
    assert by_sha[D]["user_id"] is None and by_sha[D]["reviewable"] is True
    assert [c["sha"] for c in only_binh["commits"]] == [B]
    assert len(as_admin["commits"]) == 4
    assert forbidden["commits"] == []  # the filter cannot widen a member's scope


def test_a_commit_is_found_by_its_full_or_short_id_within_the_callers_scope(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    link_accounts(db_session, world)
    base = f"/api/v1/repos/{world.project.id}/commits"
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        full = client.get(f"{base}/{A}", headers=as_user(world.an))
        short = client.get(f"{base}/{A[:7]}?skip=0", headers=as_user(world.an))
        upper = client.get(f"{base}/{B.upper()}", headers=as_user(world.admin))
        merge = client.get(f"{base}/{C[:10]}", headers=as_user(world.admin))
        stranger = client.get(f"{base}/{B[:8]}", headers=as_user(world.an))
        missing = client.get(f"{base}/{'e' * 40}", headers=as_user(world.admin))
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        # A branch named like a sha: GitLab answers its head, which is not the commit asked for.
        router.get(url__regex=rf"{API}/projects/1001/repository/commits/deadbeef").mock(
            return_value=httpx.Response(200, json={"id": A, "parent_ids": []})
        )
        router.get(url__regex=rf"{API}/projects/1001/repository/commits/{'f' * 7}").mock(
            return_value=httpx.Response(500, text="boom https://gitlab.example.com/secret")
        )
        branch = client.get(f"{base}/deadbeef", headers=as_user(world.admin))
        down = client.get(f"{base}/{'f' * 7}", headers=as_user(world.admin))
    bad = client.get(f"{base}/xyz", headers=as_user(world.admin))
    too_short = client.get(f"{base}/abc12", headers=as_user(world.admin))

    assert full.status_code == 200
    body = full.json()
    assert [c["sha"] for c in body["commits"]] == [A] and body["hidden"] == 0
    assert body["truncated"] is False and body["next_skip"] is None and body["ref"] == A
    assert body["commits"][0]["reviewable"] is True and body["commits"][0]["user_name"] == "An"
    assert [c["sha"] for c in short.json()["commits"]] == [A] and short.json()["ref"] == A
    # Upper case is read as lower; binh's commit carries its failed review.
    b = upper.json()["commits"][0]
    assert (b["sha"], b["review_status"], b["reviewable"]) == (B, "failed", True)
    m = merge.json()["commits"][0]
    assert (m["sha"], m["reviewable"], m["reason"]) == (C, False, "merge commit")
    # Someone else's commit is not shown to a member, only counted: not even its sha or date.
    hidden = stranger.json()
    assert hidden["commits"] == [] and hidden["hidden"] == 1
    assert hidden["ref"] == B[:8] and hidden["read_to"] is None
    assert branch.status_code == 404
    assert down.status_code == 502 and "gitlab.example.com" not in down.text
    assert missing.status_code == 404 and missing.json()["detail"] == "commit not found on GitLab"
    later = client.get(f"{base}/{A}?skip=1", headers=as_user(world.admin))
    assert bad.status_code == 422 and too_short.status_code == 422 and later.status_code == 422


def test_review_commits_queues_dashboard_reviews_and_explains_skips(
    client: TestClient, world: World, as_user: Any, db_session: Session, queue: FakeQueue
) -> None:
    link_accounts(db_session, world)
    path = f"/api/v1/repos/{world.project.id}/review-commits"
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        denied = client.post(
            path, json={"ref": "main", "shas": [B]}, headers=as_user(world.an)
        ).json()
        # Binh's team lead may not either; a manager of the dự án may.
        lead_denied = client.post(
            path, json={"ref": "main", "shas": [B]}, headers=as_user(world.lead)
        ).json()
        grant(db_session, world.lead, world.project.business_project_id, "manage")
        result = client.post(
            path,
            json={"ref": "main", "shas": [A, B, C, D, "e" * 40, A]},
            headers=as_user(world.lead),
        )
    assert denied == {
        "queued": [],
        "skipped": [{"sha": B, "reason": "không thuộc quyền review của bạn"}],
    }
    assert lead_denied == denied
    assert result.status_code == 202, result.text
    body = result.json()
    # A and D are new commits (rows created); B's failed review may run again; C is a merge.
    assert body["queued"] == [A, B, D]
    assert {s["sha"]: s["reason"] for s in body["skipped"]} == {
        C: "merge commit",
        "e" * 40: "không tìm thấy trên GitLab",
    }
    jobs = {args[1]: kwargs for func, args, kwargs in queue.jobs}
    assert set(jobs) == {A, B, D}
    assert jobs[A]["trigger"] == "dashboard" and jobs[A]["requested_by"] == world.lead.id
    assert jobs[A]["job_id"] == f"review-commit-{A[:12]}"
    stored = {c.sha: c for c in db_session.scalars(select(Commit).where(Commit.sha.in_([A, D])))}
    assert stored[A].project_id == world.project.id and stored[A].additions == 30
    assert stored[D].author_account_id is not None  # the noreply address became an account
    audits = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "project.review_commits").order_by(AuditLog.id)
    ).all()
    assert [a.details for a in audits] == [
        {"ref": "main", "queued": 0, "skipped": 1},
        {"ref": "main", "queued": 0, "skipped": 1},
        {"ref": "main", "queued": 3, "skipped": 2},
    ]

    # The queued rows exist already (author, trigger, requester), so the list is truthful at
    # once and a second request for the same sha is refused.
    queued_row = db_session.scalars(select(Review).where(Review.commit_sha == A)).one()
    assert (queued_row.status, queued_row.trigger, queued_row.requested_by_user_id) == (
        "queued",
        "dashboard",
        world.lead.id,
    )
    assert queued_row.author_user_id == world.an.id
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        again = client.post(
            path, json={"ref": "main", "shas": [A]}, headers=as_user(world.lead)
        ).json()
    assert again["queued"] == [] and again["skipped"][0]["reason"] == "đã có review (queued)"


def test_a_reviewed_commit_can_be_reviewed_again_as_a_new_round(
    client: TestClient, world: World, as_user: Any, db_session: Session, queue: FakeQueue
) -> None:
    link_accounts(db_session, world)
    world.binh_review.status = "done"
    db_session.flush()
    base = f"/api/v1/repos/{world.project.id}"
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        as_lead = client.get(f"{base}/commits", params={"ref": "main"}, headers=as_user(world.lead))
        as_admin = client.get(
            f"{base}/commits", params={"ref": "main"}, headers=as_user(world.admin)
        )
        plain = client.post(
            f"{base}/review-commits",
            json={"ref": "main", "shas": [B]},
            headers=as_user(world.admin),
        ).json()
        lead = client.post(
            f"{base}/review-commits",
            json={"ref": "main", "shas": [B], "again": True},
            headers=as_user(world.lead),
        ).json()
        admin = client.post(
            f"{base}/review-commits",
            json={"ref": "main", "shas": [B], "again": True},
            headers=as_user(world.admin),
        ).json()
        twice = client.post(
            f"{base}/review-commits",
            json={"ref": "main", "shas": [B], "again": True},
            headers=as_user(world.admin),
        ).json()

    # A lead does not even see Binh's commit; a manager or admin may review it again, with a
    # warning on the page.
    assert B not in {c["sha"] for c in as_lead.json()["commits"]}
    admin_b = next(c for c in as_admin.json()["commits"] if c["sha"] == B)
    assert (admin_b["reviewable"], admin_b["again"], admin_b["reason"]) == (True, True, None)

    assert plain["skipped"] == [{"sha": B, "reason": "đã có review (done)"}]
    assert lead["skipped"] == [{"sha": B, "reason": "không thuộc quyền review của bạn"}]
    assert admin == {"queued": [B], "skipped": []}
    # The new round is queued now; the second request finds it and spends nothing.
    assert twice["skipped"] == [{"sha": B, "reason": "đã có review (queued)"}]
    rounds = db_session.scalars(
        select(Review).where(Review.commit_sha == B).order_by(Review.round)
    ).all()
    assert [(r.round, r.status) for r in rounds] == [(1, "done"), (2, "queued")]
    assert rounds[0].superseded_by == rounds[1].id  # superseded once round 2 is done
    assert (rounds[1].trigger, rounds[1].requested_by_user_id) == ("dashboard", world.admin.id)
    jobs = [kwargs["job_id"] for func, args, kwargs in queue.jobs]
    assert jobs == [f"review-commit-{B[:12]}-again-2"]
    audits = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "project.review_commits").order_by(AuditLog.id)
    ).all()
    assert [(a.details or {}).get("again") for a in audits] == [None, None, [B], None]


def test_gitlab_trouble_is_reported_generically(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    base = f"/api/v1/repos/{world.project.id}"
    with respx.mock(assert_all_called=False) as router:
        router.route(host="testserver").pass_through()
        router.get(f"{API}/projects/1001/repository/branches").mock(
            return_value=httpx.Response(500, text="internal https://gitlab.example.com/secret")
        )
        router.get(f"{API}/projects/1001/repository/commits").mock(
            return_value=httpx.Response(404, json={"message": "404 Tree Not Found"})
        )
        down = client.get(f"{base}/branches", headers=admin)
        missing = client.get(f"{base}/commits", params={"ref": "nope"}, headers=admin)
    assert down.status_code == 502 and "gitlab.example.com" not in down.text
    assert missing.status_code == 404 and missing.json()["detail"] == "branch not found on GitLab"
    bad_range = client.get(
        f"{base}/commits",
        params={"ref": "main", "since": "2026-10-10T00:00:00Z", "until": "2026-10-01T00:00:00"},
        headers=admin,
    )
    assert bad_range.status_code == 422  # naive and aware values compare after normalisation


def test_review_commits_respects_repo_flags_and_batch_size(
    client: TestClient, world: World, as_user: Any, db_session: Session, settings: Any
) -> None:
    path = f"/api/v1/repos/{world.project.id}/review-commits"
    too_many = client.post(
        path,
        json={"ref": "main", "shas": ["a" * 40] * 0 + [f"{i:040x}" for i in range(51)]},
        headers=as_user(world.admin),
    )
    assert too_many.status_code == 422
    world.project.review_enabled = False
    db_session.flush()
    off = client.post(path, json={"ref": "main", "shas": [A]}, headers=as_user(world.admin))
    assert off.status_code == 409
    world.project.tracked = False
    db_session.flush()
    assert (
        client.get(
            f"/api/v1/repos/{world.project.id}/branches", headers=as_user(world.admin)
        ).status_code
        == 404
    )


def test_admin_sets_rules_and_reviews_carry_verdicts(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    admin = as_user(world.admin)
    bp = BusinessProject(name="OmiCRM")
    db_session.add(bp)
    db_session.flush()
    patched = client.patch(
        f"/api/v1/business-projects/{bp.id}",
        headers=admin,
        json={"name": "OmiCRM", "description": None, "review_rules": "- tenantId everywhere"},
    )
    assert patched.status_code == 200 and patched.json()["review_rules"] == "- tenantId everywhere"
    kept = client.patch(
        f"/api/v1/business-projects/{bp.id}",
        headers=admin,
        json={"name": "OmiCRM", "description": "x"},
    )
    assert kept.json()["review_rules"] == "- tenantId everywhere"  # omitted = unchanged
    repo = client.patch(
        f"/api/v1/projects/{world.project.id}",
        headers=admin,
        json={
            "review_rules_paths": ".claude/rules/critical/tenant-isolation.md",
            "review_rules": "  ",
        },
    )
    assert repo.status_code == 200
    assert repo.json()["review_rules_paths"] == ".claude/rules/critical/tenant-isolation.md"
    assert repo.json()["review_rules"] is None
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "project.update").order_by(AuditLog.id.desc())
    ).first()
    assert audit is not None and audit.details == {
        "review_rules_paths": 42,
        "review_rules": 2,
    }  # sizes only
    assert (
        client.patch(f"/api/v1/projects/{world.project.id}", headers=admin, json={}).status_code
        == 422
    )

    # Review branch (docs/specs/17 §Nhánh review): a branch, "*" for every branch, "" clears.
    url = f"/api/v1/projects/{world.project.id}"
    develop = client.patch(url, headers=admin, json={"review_branch": " develop "})
    assert develop.status_code == 200 and develop.json()["review_branch"] == "develop"
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "project.update").order_by(AuditLog.id.desc())
    ).first()
    assert audit is not None and audit.details == {"review_branch": "develop"}
    repos = client.get("/api/v1/repos", headers=admin).json()
    assert [r["review_branch"] for r in repos] == ["develop"]
    assert (
        client.patch(url, headers=admin, json={"review_branch": "*"}).json()["review_branch"] == "*"
    )
    assert (
        client.patch(url, headers=admin, json={"review_branch": ""}).json()["review_branch"] is None
    )
    for bad in ("two words", "../etc", "-x", "a..b", "feature/", "x.lock", "a//b", "a/.x", "@"):
        assert client.patch(url, headers=admin, json={"review_branch": bad}).status_code == 422, bad
    lead = client.patch(url, headers=as_user(world.lead), json={"review_branch": "develop"})
    assert lead.status_code == 403

    world.an_review.verdict, world.an_review.risk_score = "block", 10
    world.an_review.intent = {
        "summary": "Thêm parser",
        "matches_intent": True,
        "altitude": "right",
        "concerns": [],
    }
    db_session.flush()
    detail = client.get(f"/api/v1/reviews/{world.an_review.id}", headers=as_user(world.an)).json()
    assert (detail["verdict"], detail["risk_score"], detail["trigger"]) == ("block", 10, "webhook")
    assert detail["intent"]["summary"] == "Thêm parser"
    blocked = client.get(
        "/api/v1/reviews", params={"verdict": "block"}, headers=as_user(world.lead)
    ).json()
    assert [r["id"] for r in blocked["items"]] == [world.an_review.id]
    assert (
        client.get(
            "/api/v1/reviews", params={"verdict": "approve"}, headers=as_user(world.lead)
        ).json()["items"]
        == []
    )


def test_repo_profiles_are_readable_and_admins_can_refresh(
    client: TestClient, world: World, as_user: Any, db_session: Session, queue: FakeQueue
) -> None:
    world.project.profile = {"kind": "backend-service", "summary": "Demo", "version": 1}
    db_session.flush()
    rows = client.get("/api/v1/repos/profiles", headers=as_user(world.an)).json()
    assert rows[0]["profile"]["summary"] == "Demo" and rows[0]["deep_review"] is True
    denied = client.post(
        f"/api/v1/projects/{world.project.id}/profile/refresh", headers=as_user(world.lead)
    )
    assert denied.status_code == 403
    queued = client.post(
        f"/api/v1/projects/{world.project.id}/profile/refresh", headers=as_user(world.admin)
    )
    assert queued.status_code == 202
    assert queue.jobs[-1][0] == "app.workers.review_jobs.refresh_profile_job"
    off = client.patch(
        f"/api/v1/projects/{world.project.id}",
        headers=as_user(world.admin),
        json={"deep_review": False},
    )
    assert off.status_code == 200 and off.json()["deep_review"] is False
    world.project.allow_external_llm = False
    db_session.flush()
    refused = client.post(
        f"/api/v1/projects/{world.project.id}/profile/refresh", headers=as_user(world.admin)
    )
    assert refused.status_code == 409


def test_reviewed_commits_can_be_left_out_and_the_list_size_is_an_admin_setting(
    client: TestClient, world: World, as_user: Any, db_session: Session
) -> None:
    db_session.add(Commit(sha=A, project_id=world.project.id))
    db_session.flush()
    db_session.add(
        Review(
            target_type="commit",
            commit_sha=A,
            reviewed_sha=A,
            status="done",
            rubric_version="v1",
        )
    )
    db_session.flush()
    path = f"/api/v1/repos/{world.project.id}/commits"
    admin = as_user(world.admin)
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        everything = client.get(path, params={"ref": "main"}, headers=admin).json()
        fresh = client.get(path, params={"ref": "main", "exclude_reviewed": "true"}, headers=admin)
        saved = client.put(
            "/api/v1/admin/review-settings", headers=admin, json={"review_commits_list_max": 20}
        )
        capped = client.get(path, params={"ref": "main", "limit": 500}, headers=admin).json()
    shas = [c["sha"] for c in everything["commits"]]
    assert A in shas and everything["limit"] == 200
    body = fresh.json()
    # A (done) is gone; B's latest review failed: still listed.
    assert A not in [c["sha"] for c in body["commits"]] and B in [c["sha"] for c in body["commits"]]
    assert body["reviewed_hidden"] == 1
    assert saved.status_code == 200 and capped["limit"] == 20  # never above the admin's cap


def _paged_commits(router: respx.MockRouter, shas: list[str]) -> None:
    """GitLab's commit list of `shas` (newest first), 100 a page through X-Next-Page."""

    def page(request: httpx.Request) -> httpx.Response:
        number = int(request.url.params.get("page", "1"))
        start = (number - 1) * 100
        items = [
            {
                "id": sha,
                "short_id": sha[:8],
                "title": f"commit {start + i}",
                "author_name": "Someone",
                "author_email": "someone@company.vn",
                "committed_date": f"2026-09-{30 - (start + i) // 100:02d}T10:00:00Z",
                "parent_ids": ["0" * 40],
            }
            for i, sha in enumerate(shas[start : start + 100])
        ]
        headers = {"X-Next-Page": str(number + 1)} if start + 100 < len(shas) else {}
        return httpx.Response(200, json=items, headers=headers)

    router.get(f"{API}/projects/1001/repository/commits").mock(side_effect=page)


def test_leaving_reviewed_commits_out_reads_on_until_the_unreviewed_ones_are_reached(
    client: TestClient, world: World, as_user: Any, db_session: Session, monkeypatch: Any
) -> None:
    # 650 reviewed commits, then 50 older ones nobody reviewed: far past 5 x the list size.
    shas = [f"{i:040x}" for i in range(1, 701)]
    reviewed, unreviewed = shas[:650], shas[650:]
    db_session.add_all([Commit(sha=sha, project_id=world.project.id) for sha in reviewed])
    db_session.flush()
    db_session.add_all(
        [
            Review(
                target_type="commit",
                commit_sha=sha,
                reviewed_sha=sha,
                status="done",
                rubric_version="v1",
            )
            for sha in reviewed
        ]
    )
    db_session.flush()
    path = f"/api/v1/repos/{world.project.id}/commits"
    admin = as_user(world.admin)
    params: dict[str, Any] = {"ref": "main", "exclude_reviewed": "true", "limit": 20}
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        _paged_commits(router, shas)  # replaces the shared fake's list
        first = client.get(path, params=params, headers=admin).json()
        everything = client.get(path, params={**params, "limit": 200}, headers=admin).json()
        plain = client.get(path, params={"ref": "main", "limit": 20}, headers=admin).json()
        # Out of budget before the window ends: says how far back the read got.
        monkeypatch.setattr("app.api.routers.commits.SCAN_MAX", 200)
        cut = client.get(path, params=params, headers=admin).json()
    assert [c["sha"] for c in first["commits"]] == unreviewed[:20]
    assert first["truncated"] is True and first["reviewed_hidden"] == 650
    assert first["read_until"] is None
    assert first["next_skip"] == 670 and everything["next_skip"] is None
    assert [c["sha"] for c in everything["commits"]] == unreviewed
    assert everything["truncated"] is False and everything["scanned"] == 700
    # No filter: the newest `limit`, one page read.
    assert [c["sha"] for c in plain["commits"]] == shas[:20]
    assert plain["truncated"] is True and plain["scanned"] == 21
    assert cut["commits"] == [] and cut["truncated"] is True and cut["scanned"] == 200
    assert cut["read_until"] == "2026-09-29T10:00:00Z"
    assert cut["next_skip"] == 200 and cut["read_to"] == "2026-09-29T10:00:00Z"


def test_a_list_with_more_behind_it_is_read_on_from_next_skip(
    client: TestClient, world: World, as_user: Any, db_session: Session, monkeypatch: Any
) -> None:
    # 450 commits nobody reviewed: read 20 a request, then with a scan budget of one page.
    shas = [f"{i:040x}" for i in range(1, 451)]
    path = f"/api/v1/repos/{world.project.id}/commits"
    admin = as_user(world.admin)

    def read_all(params: dict[str, Any]) -> tuple[list[str], int]:
        found: list[str] = []
        skip: int | None = 0
        requests = 0
        while skip is not None:
            body = client.get(path, params={**params, "skip": skip}, headers=admin).json()
            requests += 1
            assert body["next_skip"] is None or body["next_skip"] > skip  # always moves on
            assert (body["next_skip"] is not None) == body["truncated"]
            found += [c["sha"] for c in body["commits"]]
            skip = body["next_skip"]
        return found, requests

    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        _paged_commits(router, shas)
        by_limit, _ = read_all({"ref": "main", "limit": 20})
        monkeypatch.setattr("app.api.routers.commits.SCAN_MAX", 100)
        by_budget, requests = read_all({"ref": "main", "exclude_reviewed": "true", "limit": 200})
        tail = client.get(path, params={"ref": "main", "skip": 449}, headers=admin).json()
        past = client.get(path, params={"ref": "main", "skip": 450}, headers=admin).json()
    assert by_limit == shas  # each commit once, none left out between two requests
    assert by_budget == shas and requests == 5
    assert [c["sha"] for c in tail["commits"]] == shas[449:] and tail["truncated"] is False
    assert past["commits"] == [] and past["next_skip"] is None


def test_commit_states_are_read_from_the_database_within_the_callers_scope(
    client: TestClient, world: World, as_user: Any, db_session: Session, queue: FakeQueue
) -> None:
    link_accounts(db_session, world)
    elsewhere = "f" * 40  # a commit stored for no repo of this dự án
    db_session.add(Commit(sha=elsewhere, project_id=None))
    binh_account = db_session.scalars(
        select(Account).where(Account.external_key == "binh.personal@gmail.com")
    ).one()
    stored = db_session.get(Commit, B)
    assert stored is not None
    stored.author_account_id = binh_account.id  # as a sync stores it
    db_session.flush()
    path = f"/api/v1/repos/{world.project.id}"
    with respx.mock(assert_all_called=False) as router:
        gitlab(router)
        queued = client.post(
            f"{path}/review-commits", json={"ref": "main", "shas": [A]}, headers=as_user(world.an)
        ).json()
    assert queued["queued"] == [A]
    # From here on GitLab is not asked: no mock is mounted, a call to it would fail the test.
    asked = {"shas": [A, B, elsewhere, "e" * 40, A]}
    as_an = client.post(f"{path}/commit-states", json=asked, headers=as_user(world.an)).json()
    as_admin = client.post(f"{path}/commit-states", json=asked, headers=as_user(world.admin)).json()
    plain_lead = client.post(
        f"{path}/commit-states", json=asked, headers=as_user(world.lead)
    ).json()
    grant(db_session, world.lead, world.project.business_project_id, "manage")
    manager = client.post(f"{path}/commit-states", json=asked, headers=as_user(world.lead)).json()
    short = client.post(
        f"{path}/commit-states", json={"shas": ["abc1234"]}, headers=as_user(world.an)
    )
    none = client.post(f"{path}/commit-states", json={"shas": []}, headers=as_user(world.an))
    # The repo moves to a dự án An is not granted: it is no repo of An's any more.
    other = BusinessProject(name="Khác")
    db_session.add(other)
    db_session.flush()
    world.project.business_project_id = other.id
    db_session.flush()
    stranger = client.post(f"{path}/commit-states", json=asked, headers=as_user(world.an))

    # An's own commit, once: queued, so not pickable; Binh's, the stranger and the unknown
    # sha are left out.
    assert [s["sha"] for s in as_an] == [A]
    assert (as_an[0]["review_status"], as_an[0]["reviewable"], as_an[0]["reason"]) == (
        "queued",
        False,
        "đang trong hàng đợi",
    )
    assert as_an[0]["review_id"] is not None
    # An admin is answered for every commit stored for this repo, and for no other.
    by_sha = {s["sha"]: s for s in as_admin}
    assert set(by_sha) == {A, B}
    assert (by_sha[B]["review_status"], by_sha[B]["reviewable"]) == ("failed", True)
    # Binh's team lead has no say over the commits here; a manager of the dự án has, and is
    # shown Binh's failed review.
    assert plain_lead == []
    managed = {s["sha"]: s for s in manager}
    assert set(managed) == {A, B}
    assert managed[B]["review_id"] == world.binh_review.id and managed[B]["reviewable"] is True
    assert short.status_code == 422 and none.status_code == 422
    assert stranger.status_code == 404
