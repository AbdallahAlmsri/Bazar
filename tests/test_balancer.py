"""Unit tests for the front-end load balancer (requests is mocked)."""
import os
import sys
import unittest
from unittest import mock

import requests
from urllib3.exceptions import NewConnectionError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "frontend"))
from balancer import Balancer, parse_urls  # noqa: E402

A, B, C = "http://a:1", "http://b:2", "http://c:3"


def refused():
    return requests.ConnectionError(mock.Mock(reason=NewConnectionError(None, "refused")))


def reset_midway():
    return requests.ConnectionError("Connection aborted")


class ParseUrls(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(parse_urls("http://a:1/, http://b:2 ,,"), [A, B])


class RoundRobin(unittest.TestCase):
    def test_alternates_between_replicas(self):
        bal = Balancer("t", [A, B])
        with mock.patch("requests.request") as req:
            for _ in range(6):
                bal.request("GET", "/x")
        used = [c.args[1] for c in req.call_args_list]
        self.assertEqual(used, [A + "/x", B + "/x"] * 3)
        self.assertEqual(bal.counts, {A: 3, B: 3})

    def test_needs_at_least_one_url(self):
        with self.assertRaises(ValueError):
            Balancer("t", [])


class Failover(unittest.TestCase):
    def test_read_skips_dead_replica(self):
        bal = Balancer("t", [A, B])
        def fake(method, url, **kw):
            if url.startswith(A):
                raise refused()
            return mock.Mock(status_code=200)
        with mock.patch("requests.request", side_effect=fake):
            for _ in range(4):
                _, replica = bal.request("GET", "/x")
                self.assertEqual(replica, B)

    def test_all_down_raises(self):
        bal = Balancer("t", [A, B])
        with mock.patch("requests.request", side_effect=refused()):
            with self.assertRaises(requests.RequestException):
                bal.request("GET", "/x")

    def test_write_retried_when_request_never_sent(self):
        bal = Balancer("t", [A, B])
        def fake(method, url, **kw):
            if url.startswith(A):
                raise refused()
            return mock.Mock(status_code=200)
        with mock.patch("requests.request", side_effect=fake):
            _, replica = bal.request("PUT", "/buy")
        self.assertEqual(replica, B)

    def test_write_not_retried_when_it_may_have_been_applied(self):
        bal = Balancer("t", [A, B])
        with mock.patch("requests.request", side_effect=reset_midway()) as req:
            with self.assertRaises(requests.ConnectionError):
                bal.request("PUT", "/buy")
        self.assertEqual(req.call_count, 1)

    def test_read_retried_after_any_network_error(self):
        bal = Balancer("t", [A, B])
        def fake(method, url, **kw):
            if url.startswith(A):
                raise reset_midway()
            return mock.Mock(status_code=200)
        with mock.patch("requests.request", side_effect=fake):
            _, replica = bal.request("GET", "/x")
        self.assertEqual(replica, B)


if __name__ == "__main__":
    unittest.main()
