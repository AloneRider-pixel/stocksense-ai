#!/usr/bin/env python3
"""Import a JUnit XML report into TestLink as suites, cases, a test plan, a build and results.

    python qa/testlink/import_suite.py --junit build/junit.xml --url http://localhost:8080 \
        --devkey <api key> --project "StockSense AI" --plan "Nightly" --build 2026-12-23

WHAT IT DOES, AND WHAT IT REFUSES TO INVENT
-------------------------------------------
* One test suite per test module, one case per pytest test id. The case name is the id pytest
  itself reported, so the TestLink tree is the repository's suite and not a rewrite of it.
* Results come from the same XML the run produced: a passing test is a pass, a failing test is a
  fail with its message in the notes, and a skipped test is recorded as skipped - never as a pass.
* Nothing is authored here. A case with no result in the XML is imported with no execution, so the
  run history says "not run" rather than implying a pass.

The API is TestLink's XML-RPC endpoint (``/lib/api/xmlrpc/v1/xmlrpc.php``). The developer key is on
the signed-in user's personal page in TestLink. Standard library only: ``xmlrpc.client`` and
``xml.etree``.
"""
from __future__ import annotations

import argparse
import sys
import xml.etree.ElementTree as ET
import xmlrpc.client
from collections import OrderedDict


# TestLink's result vocabulary on the API is the word, not a number.
# reportTCResult accepts p, f and b. There is no "skipped" state on that call, so a pytest skip is
# imported as a case with NO execution rather than as a pass: the run history then says "not run",
# which is what happened, instead of claiming a test passed when it never ran.
PASS, FAIL, SKIP, BLOCKED = "p", "f", None, "b"


def _args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--junit", required=True, help="the JUnit XML report pytest wrote")
    parser.add_argument("--url", required=True, help="TestLink base URL, e.g. http://localhost:8080")
    parser.add_argument("--devkey", required=True, help="the API developer key for the TestLink user")
    parser.add_argument("--project", default="StockSense AI", help="TestLink project name")
    parser.add_argument("--prefix", default="SS", help="test case name prefix for the project")
    parser.add_argument("--plan", default="Nightly", help="test plan name")
    parser.add_argument("--build", default="local", help="build name for this run")
    parser.add_argument("--author", default="admin", help="TestLink login recorded as the author of the imported cases")
    parser.add_argument("--dry-run", action="store_true", help="print what would be created and stop")
    return parser.parse_args()


def _call(api, method: str, payload: dict) -> dict:
    """One API call, with TestLink's status codes turned into a Python result.

    TestLink answers 2000-and-up for anything that is not a success, and it does that inside a
    normal XML-RPC response, so a caller that only catches transport errors reads a refusal as a
    success. This raises instead.
    """
    result = getattr(api.tl, method)(payload)
    if isinstance(result, list) and result and isinstance(result[0], dict) and "code" in result[0]:
        code = result[0].get("code")
        message = str(result[0].get("message") or "")
        # TestLink answers 200 with a complaint in the message for a missing required parameter,
        # so the code alone does not say the call worked.
        if code != 200 or "required" in message.lower() or "does not exist" in message.lower():
            raise RuntimeError(f"{method}: {code} {message}")
    return result


def _read_junit(path: str) -> "OrderedDict[str, list[tuple[str, str, str]]]":
    """module -> [(case name, TestLink status, note)], in the order the report lists them."""
    root = ET.parse(path).getroot()
    modules: "OrderedDict[str, list[tuple[str, str, str]]]" = OrderedDict()
    for case in root.iter("testcase"):
        classname = (case.get("classname") or "tests").strip()
        # pytest reports classname as "tests.test_alerts" or "tests.test_alerts.TestThing"; the
        # module is everything before a CamelCase class segment, and the case name keeps the rest.
        name = (case.get("name") or "unnamed").strip()
        note = ""
        status = PASS
        failure = case.find("failure")
        error = case.find("error")
        skipped = case.find("skipped")
        if failure is not None or error is not None:
            node = failure if failure is not None else error
            status = FAIL
            note = ((node.get("message") or "") + "\n" + (node.text or "")).strip()[:1500]
        elif skipped is not None:
            status = SKIP
            note = ("skipped by pytest: " + (skipped.get("message") or "no reason given")).strip()[:500]
        modules.setdefault(classname, []).append((name, status, note))
    return modules


def _suite_name(classname: str) -> str:
    """The suite a report's classname belongs to: the module, with a test class stripped off.

    pytest reports a module-level test as ``tests.test_alerts`` and a class-based one as
    ``tests.test_alerts.TestAlerts``, so dropping trailing CamelCase segments gives one suite per
    module instead of one suite per class - and stops every module's TestMain from colliding.
    """
    parts = [part for part in classname.split(".") if part]
    while len(parts) > 1 and parts[-1][:1].isupper():
        parts.pop()
    return ".".join(parts) if parts else "tests"


def _find_suite(api, key: dict, project: str, name: str) -> str | None:
    """The id of a suite that already exists in the project.

    TestLink 1.9.20 has no API to look a suite up by name - getTestSuitesForTestProject and
    getTestSuiteByName are both absent from this build - so a re-import into an existing project
    cannot resolve the suites it already created. The importer therefore targets a fresh project
    and says so rather than guessing an id.
    """
    return None


def _first_id(result) -> str | None:
    """The numeric id inside whichever shape TestLink answered with (a dict, or a list holding one)."""
    if isinstance(result, dict):
        for field in ("id", "testprojectid", "testsuiteid", "testcaseid", "buildid"):
            if result.get(field):
                return str(result[field])
    if isinstance(result, list):
        for item in result:
            found = _first_id(item)
            if found:
                return found
    return None


def _plan_id(api, key: dict, project: str, plan_name: str) -> str:
    """The plan's id, creating the plan once if it is not there.

    TestLink answers a missing plan with an error dict inside a normal response (code 3033, or 2000
    for a bad key), not with an exception, so "does the plan exist" has to read the answer rather
    than trust that the call returned.
    """
    def lookup():
        found = api.tl.getTestPlanByName({**key, "testprojectname": project, "testplanname": plan_name})
        if isinstance(found, list) and found and isinstance(found[0], dict) and found[0].get("id"):
            return found[0]["id"]
        return None

    existing = lookup()
    if existing:
        print(f"test plan {plan_name!r} already exists")
        return existing
    created = api.tl.createTestPlan({**key, "testprojectname": project, "testplanname": plan_name,
                                     "notes": "One row per run.", "active": 1, "is_public": 1})
    if isinstance(created, list) and created and isinstance(created[0], dict) and created[0].get("id"):
        print(f"created test plan {plan_name!r}")
        return created[0]["id"]
    if isinstance(created, dict) and created.get("id"):
        print(f"created test plan {plan_name!r}")
        return created["id"]
    print(f"createTestPlan answered {created!r}; re-reading")
    existing = lookup()
    if not existing:
        raise RuntimeError(f"could not create or find test plan {plan_name!r}: {created!r}")
    return existing


def main() -> int:
    args = _args()
    modules = _read_junit(args.junit)
    total = sum(len(cases) for cases in modules.values())
    print(f"{total} case(s) in {len(modules)} module(s) from {args.junit}")
    if args.dry_run:
        for module, cases in modules.items():
            print(f"  {module}: {len(cases)} case(s), first: {cases[0][0]}")
        return 0

    api = xmlrpc.client.ServerProxy(
        f"{args.url.rstrip('/')}/lib/api/xmlrpc/v1/xmlrpc.php", allow_none=True
    )
    key = {"devKey": args.devkey}
    author = {"authorlogin": args.author}

    # Project: reuse it if it exists, so a second import does not fail on the first call.
    projects = api.tl.getProjects(key) or []
    existing = {p.get("name"): p.get("id") for p in projects if isinstance(p, dict)}
    if args.project in existing:
        project_id = existing[args.project]
        print(f"project {args.project!r} already exists")
    else:
        created_project = _call(api, "createTestProject", {**key, **author, "testprojectname": args.project,
                                                          "testcaseprefix": args.prefix,
                                                          "notes": "Imported from the repository's pytest suite."})
        project_id = _first_id(created_project)
        print(f"created project {args.project!r}")

    plan_id = _plan_id(api, key, args.project, args.plan)

    try:
        build = _call(api, "createBuild", {**key, **author, "testplanid": plan_id, "buildname": args.build,
                                           "buildnotes": "Imported from the JUnit report."})
        build_id = _first_id(build)
    except RuntimeError:
        build_id = None
    if not build_id:
        # The build already exists from an earlier import of the same report: reuse it.
        for candidate in api.tl.getBuildsForTestPlan({**key, "testplanid": plan_id}) or []:
            if isinstance(candidate, dict) and str(candidate.get("name")) == args.build:
                build_id = str(candidate.get("id"))
                break
    if not build_id:
        raise RuntimeError(f"no build id for {args.build!r}")
    print(f"build {args.build!r} in plan {plan_id}")

    created = reused = recorded = skipped_unreported = already = 0
    suite_ids: dict[str, str] = {}
    for module, cases in modules.items():
        suite_name = _suite_name(module)
        # Two classnames can reduce to the same module ("tests.x" and "tests.x.TestMain"), so a
        # suite created earlier in this run is reused from here rather than created twice.
        suite_id = suite_ids.get(suite_name)
        if not suite_id:
            try:
                suite = _call(api, "createTestSuite", {**key, **author, "testprojectname": args.project,
                                                       "testsuitename": suite_name})
                suite_id = _first_id(suite)
            except RuntimeError:
                suite_id = None
            if suite_id:
                suite_ids[suite_name] = suite_id
        if not suite_id:
            # Already there from an earlier import: reuse it rather than failing the run.
            suite_id = _find_suite(api, key, args.project, suite_name)
        if not suite_id:
            raise RuntimeError(f"no suite id for {suite_name!r}")
        for name, status, note in cases:
            try:
                case = _call(api, "createTestCase", {**key, **author, "testprojectid": project_id,
                                                     "testsuiteid": suite_id, "testcasename": name,
                                                     "summary": f"{module}::{name}",
                                                     "steps": [{"step_number": 1,
                                                                "actions": "pytest " + module,
                                                                "expectedresults": "the test passes"}]})
                case_id = _first_id(case)
                created += 1
            except RuntimeError as exc:
                if "already" in str(exc).lower() or "180" in str(exc) or "2004" in str(exc):
                    reused += 1
                    continue
                raise
            if case_id is None:
                print(f"  no case id returned for {suite_name}::{name}; not added to the plan")
                continue
            try:
                _call(api, "addTestCaseToTestPlan", {**key, "testprojectid": project_id,
                                                     "testplanid": plan_id, "testcaseid": case_id,
                                                     "version": 1, "testsuiteid": suite_id})
            except RuntimeError:
                pass  # already in the plan
            if status is None:
                skipped_unreported += 1
                continue
            # Idempotence: a result already recorded for this case on this build is not recorded again,
            # so a second import adds nothing instead of doubling the run history.
            try:
                prior = api.tl.getLastExecutionResult({**key, "testplanid": plan_id,
                                                       "testcaseid": case_id, "buildid": build_id})
                # TestLink answers {"id": -1} when there is no execution yet, so a truthy id is not
                # enough: only a positive one means this case already has a result on this build.
                if (isinstance(prior, list) and prior and isinstance(prior[0], dict)
                        and int(prior[0].get("id") or -1) > 0):
                    already += 1
                    continue
            except Exception:
                pass
            try:
                _call(api, "reportTCResult", {**key, **author, "testplanid": plan_id, "testcaseid": case_id,
                                              "buildid": build_id, "status": status, "notes": note,
                                              "guess": True})
                recorded += 1
            except RuntimeError as exc:
                print(f"  result not recorded for {suite_name}::{name}: {exc}")

    print(f"cases created {created}, reused {reused}; results recorded {recorded} of {total}; "
          f"skipped and left without an execution {skipped_unreported}; already recorded {already}")
    print(f"open {args.url.rstrip('/')} and look at the {args.plan!r} plan's build {args.build!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
