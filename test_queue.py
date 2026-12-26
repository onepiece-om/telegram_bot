import unittest

import random_chat as rc


class QueueLimits(unittest.TestCase):
    def test_only_waiting_adults_have_no_time_limit(self):
        self.assertTrue(rc.searching_adult(rc.Entry(1, phase="wait", age=25)))
        self.assertFalse(rc.searching_adult(rc.Entry(2, phase="wait", age=15)))
        self.assertFalse(rc.searching_adult(rc.Entry(3, phase="confirm", age=25)))
        self.assertFalse(rc.searching_adult(rc.Entry(4, phase="active", age=25)))


if __name__ == "__main__":
    unittest.main()
