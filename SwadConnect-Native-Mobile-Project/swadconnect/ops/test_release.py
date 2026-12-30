"""No AWS writes: verify release orchestration with mocked cloud boundaries."""
import unittest
from unittest.mock import patch
from argparse import Namespace
from aws_release import release

DIGEST="repo@sha256:"+"a"*64
OLDER="repo@sha256:"+"b"*64
NEW="a"*40
OLD="b"*40

class ReleaseTests(unittest.TestCase):
    def args(self):
        return Namespace(stack="swad-test",bucket="private-template-bucket",role="role",api=DIGEST,web=DIGEST,
                         release=NEW,bootstrap=False,apply=True)
    def run_case(self,fail_migrate=False,fail_smoke=False,first=False):
        old={"Environment":"staging","EnableServices":"false" if first else "true","ApiImage":OLDER,"WebImage":OLDER,"Release":OLD}
        order=[]
        def deploy(s,b,params,role):order.append(("deploy",params))
        def task(o,kind):
            order.append(("task",kind))
            if fail_migrate:raise RuntimeError("test migration failure")
        def wait(o,rev):
            order.append(("wait",rev))
            if fail_smoke and rev==NEW:raise RuntimeError("test smoke failure")
        with patch("aws_release.stack",return_value=({"Database":"test"},old)),patch("aws_release.snapshot",side_effect=lambda _:order.append(("snapshot",None)) or "snap"),patch("aws_release.deploy",side_effect=deploy),patch("aws_release.task",side_effect=task),patch("aws_release.wait_services",side_effect=wait):
            if fail_migrate or fail_smoke:
                with self.assertRaises(RuntimeError):release(self.args())
            else:release(self.args())
        return order
    def test_sequence(self):
        calls=self.run_case()
        self.assertEqual([c[0] for c in calls],["snapshot","deploy","task","deploy","wait"])
        self.assertEqual(calls[1][1],{"MigrationImage":DIGEST})
    def test_migration_failure_never_updates_services(self):
        self.assertEqual([c[0] for c in self.run_case(fail_migrate=True)],["snapshot","deploy","task"])
    def test_smoke_failure_reverts_old_images_only(self):
        calls=self.run_case(fail_smoke=True)
        self.assertEqual(calls[-2][1],{"ApiImage":OLDER,"WebImage":OLDER,"Release":OLD,"EnableServices":"true"})
        self.assertEqual(calls[-1],("wait",OLD))
    def test_first_release_failure_disables_services(self):
        self.assertEqual(self.run_case(fail_smoke=True,first=True)[-1],("deploy",{"EnableServices":"false"}))
