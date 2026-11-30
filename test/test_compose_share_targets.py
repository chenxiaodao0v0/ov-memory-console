"""分享目标校验：目前只允许全员共享区。"""

import unittest

from src.core.ovclient import OVError
from src.views.composeviews import _share_targets


class ShareTargetsTests(unittest.TestCase):
    def test_defaults_to_global(self):
        self.assertEqual(_share_targets({}), [{"scope": "global"}])

    def test_accepts_explicit_global(self):
        self.assertEqual(_share_targets({"targets": [{"scope": "global"}]}),
                         [{"scope": "global"}])

    def test_rejects_team_scope(self):
        with self.assertRaises(OVError) as ctx:
            _share_targets({"targets": [{"scope": "team", "team_id": "t1"}]})
        self.assertIn("全员共享区", str(ctx.exception))

    def test_rejects_mixed_scope(self):
        with self.assertRaises(OVError):
            _share_targets({"targets": [{"scope": "global"},
                                        {"scope": "team", "team_id": "t1"}]})


if __name__ == "__main__":
    unittest.main()
