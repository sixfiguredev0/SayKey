import io
import json
import socket
from threading import Event, Thread
import unittest
from unittest import mock

from saykey import cleanup


class Response(io.BytesIO):
    def __init__(self, body, status=200):
        super().__init__(body)
        self.status = status


def event_stream(*events):
    return Response(b"".join(b"data: " + json.dumps(event).encode() + b"\r\n\r\n"
                             for event in events))


class CleanupTests(unittest.TestCase):
    def run_cleanup(self, response):
        catalog = {"models": [
            {"visibility": "list", "slug": "gpt-other"},
            {"visibility": "list", "slug": "gpt-6.2-sol"},
        ]}
        connection = mock.Mock(sock=None)
        connection.getresponse.side_effect = [Response(json.dumps(catalog).encode()), response]
        with mock.patch.object(cleanup.http.client, "HTTPSConnection", return_value=connection) as connect:
            result = cleanup.cleanup_transcript("уговорката е за четвъртък", "selected-account-token")
        self.assertEqual(connect.call_args.args, ("api.openai.com",))
        return result, connection.request.call_args_list

    def test_completed_stream_uses_selected_token_and_sends_only_transcript_text(self):
        result, requests = self.run_cleanup(event_stream(
            {"type": "response.output_text.delta", "delta": "Уговорката е "},
            {"type": "response.output_text.delta", "delta": "за четвъртък."},
            {"type": "response.completed"},
        ))
        self.assertEqual(result, "Уговорката е за четвъртък.")
        self.assertEqual([request.args[:2] for request in requests],
                         [("GET", "/v1/models"), ("POST", "/v1/responses")])
        for request in requests:
            self.assertEqual(request.args[3]["Authorization"], "Bearer selected-account-token")
        body = json.loads(requests[1].args[2])
        self.assertEqual(body["model"], "gpt-6.2-sol")
        self.assertEqual(body["input"], [{"role": "user", "content": "уговорката е за четвъртък"}])
        self.assertIs(body["store"], False)
        self.assertIs(body["stream"], True)

    def test_partial_stream_is_rejected(self):
        with self.assertRaisesRegex(cleanup.CleanupError, "complete cleanup result"):
            self.run_cleanup(event_stream({"type": "response.output_text.delta", "delta": "partial"}))

    def test_streamed_quota_error_is_reported_without_raw_server_details(self):
        response = event_stream({"type": "response.failed", "response": {"error": {
            "code": "subscription_sharing_usage_limit_exceeded", "message": "private server details",
        }}})
        with self.assertRaisesRegex(cleanup.CleanupError, "Manage usage") as raised:
            self.run_cleanup(response)
        self.assertNotIn("private server details", str(raised.exception))

    def test_stream_size_is_bounded(self):
        with mock.patch.object(cleanup, "_MAX_STREAM_BYTES", 32):
            with self.assertRaisesRegex(cleanup.CleanupError, "too large"):
                self.run_cleanup(Response(b"data: " + b"x" * 100))

    def assert_blocked_stream_stops(self, *, cancel):
        reading = Event()
        stop_writing = Event()
        cancellation = cleanup.CleanupCancellation()
        errors = []

        receiver, sender = socket.socketpair()
        with receiver, sender:
            with receiver.makefile("rb") as stream:
                response = mock.Mock(status=200)

                def read_line(size):
                    reading.set()
                    return stream.readline(size)

                response.readline.side_effect = read_line
                connection = mock.Mock(sock=receiver)
                catalog = Response(b'{"models":[{"visibility":"list","slug":"gpt-test"}]}')
                connection.getresponse.side_effect = [catalog, response]

                def work():
                    try:
                        cleanup.cleanup_transcript("test transcript", "fake-token", timeout=5 if cancel else 0.2,
                                                   cancellation=cancellation)
                    except cleanup.CleanupError as error:
                        errors.append(str(error))

                def trickle():
                    while not stop_writing.wait(0.01):
                        try:
                            sender.sendall(b"x")
                        except OSError:
                            break

                worker = Thread(target=work, daemon=True)
                writer = Thread(target=trickle, daemon=True)
                with mock.patch.object(cleanup.http.client, "HTTPSConnection", return_value=connection):
                    writer.start()
                    worker.start()
                    try:
                        self.assertTrue(reading.wait(1), "cleanup never reached the blocked read")
                        if cancel:
                            cancellation.set()
                            cancellation.expire()
                        worker.join(1)
                        self.assertFalse(worker.is_alive(), "cleanup read did not stop")
                    finally:
                        stop_writing.set()
                        sender.shutdown(socket.SHUT_WR)
                        worker.join(1)
                        writer.join(1)
        self.assertEqual(errors, ["ChatGPT cleanup was canceled." if cancel else "ChatGPT cleanup timed out."])

    def test_cancellation_interrupts_blocked_read(self):
        self.assert_blocked_stream_stops(cancel=True)

    def test_deadline_interrupts_slow_trickle_read(self):
        self.assert_blocked_stream_stops(cancel=False)

    def test_early_watchdog_signal_is_still_classified_as_timeout(self):
        with mock.patch.object(cleanup, "monotonic", return_value=0):
            self.assert_blocked_stream_stops(cancel=False)
