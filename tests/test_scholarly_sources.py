import io
from http.client import IncompleteRead
import json
import os
import unittest
from unittest.mock import Mock, patch
from urllib import error

from reproproof import scholarly_sources as sources


def response(data, headers=None):
    body = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
    result = io.BytesIO(body)
    result.headers = headers or {}
    return result


def work(**changes):
    result = {
        "id": "https://openalex.org/W1234",
        "doi": "https://doi.org/10.1234/TEST",
        "title": "<b>Distributed scheduling</b>",
        "publication_year": 2025,
        "authorships": [{"author": {"display_name": "Alice Li"}}, None, {"author": None}],
        "primary_location": {"source": {"display_name": "Scheduling Journal"}},
        "open_access": {"is_oa": True, "oa_status": "green"},
        "best_oa_location": {
            "is_oa": True, "pdf_url": "https://arxiv.org/pdf/2501.12345",
            "landing_page_url": "https://arxiv.org/abs/2501.12345",
            "version": "acceptedVersion", "license": "cc-by",
        },
        "cited_by_count": 42,
        "abstract_inverted_index": {"Scheduling": [0], "improves": [1], "throughput.": [2]},
    }
    result.update(changes)
    return result


class ScholarlySourceTests(unittest.TestCase):
    def test_search_normalizes_fields_without_claiming_fulltext(self):
        with patch.object(sources, "_request_json", return_value={"results": [work()]}) as read:
            result = sources.search_openalex("distributed scheduling", 5)[0]
        self.assertEqual(result["title"], "Distributed scheduling")
        self.assertEqual(result["doi"], "10.1234/test")
        self.assertEqual(result["authors"], ["Alice Li"])
        self.assertEqual(result["abstract"], "Scheduling improves throughput.")
        self.assertEqual(result["year"], 2025)
        self.assertEqual(result["venue"], "Scheduling Journal")
        self.assertEqual(result["provider"], "openalex")
        self.assertEqual(result["openalex_id"], "https://openalex.org/W1234")
        self.assertEqual(result["url"], "https://doi.org/10.1234/test")
        self.assertEqual(result["cited_by_count"], 42)
        self.assertIsNone(result["license"])
        self.assertIsNone(result["version"])
        self.assertTrue(all(item["license"] == "cc-by" for item in result["oa_locations"]))
        self.assertTrue(all(item["version"] == "acceptedVersion" for item in result["oa_locations"]))
        self.assertEqual(result["access_level"], "abstract")
        self.assertIsNone(result["fulltext_url"])
        self.assertEqual([item["format"] for item in result["oa_locations"]], ["pdf", "html"])
        self.assertTrue(all(item["provider"] == "openalex" for item in result["oa_locations"]))
        self.assertIn("retrieved_at", result)
        self.assertIn("search=distributed+scheduling", result["discovery_url"])
        self.assertEqual(read.call_args.args[:2], ("openalex", "/works"))

    def test_search_tolerates_null_metadata_and_ignores_malformed_rows(self):
        sparse = work(authorships=None, primary_location=None, open_access=None,
                      best_oa_location=None, abstract_inverted_index=None,
                      publication_year=True, cited_by_count="not a number")
        with patch.object(sources, "_request_json", return_value={"results": [None, {}, sparse]}):
            result = sources.search_openalex("query", 3)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["authors"], [])
        self.assertEqual(result[0]["oa_locations"], [])
        self.assertEqual(result[0]["access_level"], "metadata")
        self.assertIsNone(result[0]["year"])
        self.assertIsNone(result[0]["cited_by_count"])
        self.assertIsNone(result[0]["license"])

    def test_search_text_lengths_fit_library_constraints(self):
        oversized = work(title="t" * 3000, authorships=[{"author": {"display_name": "a" * 1000}}])
        with patch.object(sources, "_request_json", return_value={"results": [oversized]}):
            result = sources.search_openalex("query", 1)[0]
        self.assertEqual(len(result["title"]), 2000)
        self.assertEqual(len(result["authors"][0]), 500)

    def test_abstract_reconstruction_rejects_unbounded_or_invalid_positions(self):
        index = {"third": [2], "first": [0, 999999999999], "second": [1],
                 "invalid": [-1, True, "3", 3.0], "collision": [0], "bad": None}
        self.assertEqual(sources._abstract(index), "first second third")
        self.assertEqual(sources._abstract(None), "")
        with patch.object(sources, "MAX_ABSTRACT_POSITIONS", 4), patch.object(sources, "MAX_ABSTRACT_CHARS", 10):
            abstract = sources._abstract({"longword": list(range(100)), "ignored": [3]})
        self.assertLessEqual(len(abstract), 10)
        self.assertNotIn("ignored", abstract)

    def test_candidate_urls_exclude_credentials_private_literals_and_non_https(self):
        unsafe = ["http://arxiv.org/pdf/1", "file:///etc/passwd", "javascript:alert(1)",
                  "https://user:secret@arxiv.org/pdf/1", "https://@arxiv.org/pdf/1",
                  "https://127.0.0.1/paper", "https://10.0.0.1/paper", "https://169.254.169.254/",
                  "https://[::1]/paper", "https://[fc00::1]/paper", "https://224.0.0.1/paper",
                  "https://2130706433/", "https://0177.0.0.1/", "https://0x7f000001/",
                  "https://127%2e0.0.1/", "https://localhost/", "https://machine.local/paper",
                  "https://arxiv.org:8080/paper", "https://arxiv.org\\@127.0.0.1/paper",
                  "https://arxiv.org/paper?access_token=secret", "https://arxiv.org/paper?api_key=secret",
                  "https://arxiv.org/paper?X-Amz-Signature=secret", "https://arxiv.org/paper?sig=secret",
                  "https://arxiv.org/paper?auth%5Ftoken=secret", "https://arxiv.org/paper?email=private%40host.org",
                  "https://arxiv.org/paper\n"]
        for url in unsafe:
            with self.subTest(url=url):
                self.assertIsNone(sources._safe_location_url(url))
        self.assertEqual(sources._safe_location_url("https://arxiv.org/pdf/1?download=1#page=2"),
                         "https://arxiv.org/pdf/1?download=1")

    def test_locations_are_deduplicated_and_non_open_primary_is_not_a_candidate(self):
        sample = work(primary_location={"is_oa": False, "pdf_url": "https://publisher.org/paywall.pdf"})
        sample["locations"] = [sample["best_oa_location"],
                               {"is_oa": True, "pdf_url": "https://arxiv.org/pdf/1?token=secret"},
                               {"is_oa": False, "pdf_url": "https://publisher.org/closed.pdf"}]
        locations = sources._openalex_locations(sample)
        self.assertEqual(len(locations), 2)
        self.assertTrue(all("arxiv.org" in item["url"] for item in locations))

    def test_key_uses_header_and_never_enters_discovery_record(self):
        opener = Mock()
        opener.open.return_value = response({"results": [work()]})
        with patch.dict(os.environ, {"OPENALEX_API_KEY": "test-private-api-key"}, clear=True), \
                patch.object(sources.request, "build_opener", return_value=opener):
            result = sources.search_openalex("query", 1)
        req = opener.open.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"), "Bearer test-private-api-key")
        self.assertNotIn("test-private-api-key", req.full_url)
        self.assertNotIn("api_key", req.full_url)
        self.assertNotIn("test-private-api-key", json.dumps(result))
        self.assertEqual(opener.open.call_args.kwargs["timeout"], sources.TIMEOUT)

    def test_key_is_optional_and_invalid_key_never_reaches_network(self):
        opener = Mock()
        opener.open.return_value = response({"results": []})
        with patch.dict(os.environ, {}, clear=True), patch.object(sources.request, "build_opener", return_value=opener):
            self.assertEqual(sources.search_openalex("query", 1), [])
        self.assertIsNone(opener.open.call_args.args[0].get_header("Authorization"))
        with patch.dict(os.environ, {"OPENALEX_API_KEY": "test-secret\nheader"}, clear=True), \
                patch.object(sources.request, "build_opener") as build:
            with self.assertRaises(sources.SourceError) as caught:
                sources.search_openalex("query", 1)
        self.assertEqual(caught.exception.status, "auth_required")
        build.assert_not_called()
        self.assertNotIn("secret", str(caught.exception))

    def test_http_statuses_are_structured_without_leaking_body_url_or_credentials(self):
        expected = {400: "invalid_request", 401: "auth_required", 403: "auth_required", 404: "not_found",
                    410: "endpoint_unavailable", 422: "invalid_request", 429: "rate_limited",
                    302: "redirect_blocked", 503: "source_unavailable"}
        for code, status in expected.items():
            with self.subTest(code=code):
                failure = error.HTTPError("https://api.openalex.org/works?api_key=test-secret-key", code,
                                          "private@host.org", {}, io.BytesIO(b"sensitive-server-body"))
                opener = Mock(); opener.open.side_effect = failure
                with patch.dict(os.environ, {"OPENALEX_API_KEY": "test-secret-key"}, clear=True), \
                        patch.object(sources.request, "build_opener", return_value=opener):
                    with self.assertRaises(sources.SourceError) as caught:
                        sources.search_openalex("query", 1)
                self.assertEqual(caught.exception.status, status)
                self.assertEqual(caught.exception.http_status, code)
                for secret in ("test-secret-key", "private@host.org", "sensitive-server-body"):
                    self.assertNotIn(secret, str(caught.exception))
                self.assertEqual(opener.open.call_count, 1)

    def test_reader_is_bounded_rejects_invalid_json_and_does_not_follow_redirects(self):
        for payload, headers, status in [(b"x" * 30, {}, "response_too_large"),
                                         (b"{}", {"Content-Length": "30"}, "response_too_large"),
                                         (b"{broken", {}, "invalid_response"),
                                         (b"[]", {}, "invalid_response"),
                                         (b"{}", {"Content-Length": "invalid"}, "invalid_response")]:
            with self.subTest(payload=payload, headers=headers):
                opener = Mock(); opener.open.return_value = response(payload, headers)
                with patch.object(sources, "MAX_BYTES", 20), \
                        patch.object(sources.request, "build_opener", return_value=opener), \
                        patch.dict(os.environ, {}, clear=True):
                    with self.assertRaises(sources.SourceError) as caught:
                        sources._request_json("openalex", "/works")
                self.assertEqual(caught.exception.status, status)
        self.assertIsNone(sources._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.test/"))

    def test_reader_redacts_transport_errors(self):
        opener = Mock(); opener.open.side_effect = error.URLError("test-secret-key private@host.org")
        with patch.object(sources.request, "build_opener", return_value=opener), patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(sources.SourceError) as caught:
                sources.search_openalex("query", 1)
        self.assertEqual(caught.exception.status, "connection_error")
        self.assertNotIn("test-secret-key", str(caught.exception))
        self.assertNotIn("private@host.org", str(caught.exception))

    def test_incomplete_response_and_error_json_are_not_successful_no_oa(self):
        for failure in (IncompleteRead(b"secret-body", 100),):
            opener = Mock(); opener.open.side_effect = failure
            with patch.object(sources.request, "build_opener", return_value=opener), patch.dict(os.environ, {}, clear=True):
                result = sources.lookup_open_access("10.1234/test")
            self.assertEqual(result["attempts"][0]["status"], "connection_error")
            self.assertNotIn("secret-body", json.dumps(result))
        opener = Mock(); opener.open.return_value = response({"error": "secret-body", "doi": "10.1234/test"})
        with patch.object(sources.request, "build_opener", return_value=opener), patch.dict(os.environ, {}, clear=True):
            result = sources.lookup_open_access("10.1234/test")
        self.assertEqual(result["attempts"][0]["status"], "invalid_response")
        self.assertNotIn("secret-body", json.dumps(result))

    def test_lookup_stops_after_openalex_finds_candidates(self):
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@host.org"}, clear=True), \
                patch.object(sources, "_request_json", return_value=work()) as read:
            result = sources.lookup_open_access("https://doi.org/10.1234/TEST")
        self.assertEqual(read.call_count, 1)
        self.assertEqual(read.call_args.args, ("openalex", "/works/doi:10.1234/test"))
        self.assertEqual(result["attempts"][0]["status"], "candidates_found")
        self.assertEqual(len(result["locations"]), 2)

    def test_no_open_access_is_distinct_from_missing_record_and_connection_failure(self):
        cases = [({"id": "https://openalex.org/W1", "doi": "10.1234/test", "open_access": {"is_oa": False}}, "no_open_access"),
                 (sources.SourceError("No matching source record.", "not_found", 404), "not_found"),
                 (sources.SourceError("API connection failed.", "connection_error"), "connection_error")]
        for value, status in cases:
            with self.subTest(status=status), patch.dict(os.environ, {}, clear=True):
                kwargs = {"side_effect": value} if isinstance(value, Exception) else {"return_value": value}
                with patch.object(sources, "_request_json", **kwargs) as read:
                    result = sources.lookup_open_access("10.1234/test")
            self.assertEqual(result["locations"], [])
            self.assertEqual(result["attempts"][0]["status"], status)
            self.assertEqual(result["attempts"][1]["status"], "not_configured")
            self.assertEqual(read.call_count, 1)

    def test_openalex_lookup_rejects_missing_or_mismatched_doi_before_using_locations(self):
        for returned, status in [(None, "invalid_response"), ("malformed", "invalid_response"),
                                 ("https://doi.org/10.1234/other", "identity_mismatch")]:
            with self.subTest(doi=returned), patch.dict(os.environ, {}, clear=True), \
                    patch.object(sources, "_request_json", return_value=work(doi=returned)):
                result = sources.lookup_open_access("10.1234/test")
            self.assertEqual(result["locations"], [])
            self.assertEqual(result["attempts"][0]["status"], status)
            self.assertEqual(result["attempts"][1]["status"], "not_configured")

    def test_unpaywall_lookup_rejects_missing_or_mismatched_doi_before_using_locations(self):
        for returned, status in [(None, "invalid_response"), ("10.1234/other", "identity_mismatch")]:
            payload = {"doi": returned, "is_oa": True,
                       "best_oa_location": {"url_for_pdf": "https://repository.org/wrong-paper.pdf"}}
            with self.subTest(doi=returned), patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@host.org"}, clear=True), \
                    patch.object(sources, "_request_json", side_effect=[work(best_oa_location=None), payload]):
                result = sources.lookup_open_access("10.1234/test")
            self.assertEqual(result["locations"], [])
            self.assertEqual([item["status"] for item in result["attempts"]], ["no_open_access", status])

    def test_valid_unpaywall_fallback_can_recover_from_openalex_identity_mismatch(self):
        payload = {"doi": "https://doi.org/10.1234/TEST", "is_oa": True,
                   "best_oa_location": {"url_for_pdf": "https://repository.org/correct-paper.pdf"}}
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@host.org"}, clear=True), \
                patch.object(sources, "_request_json", side_effect=[work(doi="10.1234/other"), payload]):
            result = sources.lookup_open_access("10.1234/test")
        self.assertEqual([item["status"] for item in result["attempts"]], ["identity_mismatch", "candidates_found"])
        self.assertEqual([item["url"] for item in result["locations"]], ["https://repository.org/correct-paper.pdf"])

    def test_unpaywall_is_doi_only_and_preserves_location_provenance(self):
        payload = {"doi": "10.1234/test", "is_oa": True,
                   "best_oa_location": {"url_for_pdf": "https://repository.org/paper.pdf",
                                        "url_for_landing_page": "https://repository.org/item/123",
                                        "version": "acceptedVersion", "license": "cc-by-nc"}}
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@host.org"}, clear=True), \
                patch.object(sources, "_request_json", side_effect=[work(best_oa_location=None), payload]) as read:
            result = sources.lookup_open_access("10.1234/test")
        self.assertEqual(read.call_args.args, ("unpaywall", "/v2/10.1234/test", {"email": "contact@host.org"}))
        self.assertEqual([entry["status"] for entry in result["attempts"]], ["no_open_access", "candidates_found"])
        self.assertEqual(result["locations"][0], {"url": "https://repository.org/paper.pdf", "format": "pdf",
                         "provider": "unpaywall", "version": "acceptedVersion", "license": "cc-by-nc"})
        self.assertNotIn("contact@host.org", json.dumps(result))

    def test_unpaywall_missing_pdf_does_not_mislabel_landing_page(self):
        payload = {"doi": "10.1234/test", "is_oa": True,
                   "best_oa_location": {"url": "https://repository.org/item/1",
                                        "url_for_pdf": None, "url_for_landing_page": "https://repository.org/item/1"}}
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "contact@host.org"}, clear=True), \
                patch.object(sources, "_request_json", side_effect=[work(best_oa_location=None), payload]):
            result = sources.lookup_open_access("10.1234/test")
        self.assertEqual(len(result["locations"]), 1)
        self.assertEqual(result["locations"][0]["format"], "html")

    def test_lookup_attempts_do_not_leak_secrets_on_real_http_failure_path(self):
        opener = Mock()
        opener.open.side_effect = [
            error.HTTPError("https://api.openalex.org/works?api_key=test-secret-key", 429, "test-secret-key", {}, io.BytesIO(b"secret-body")),
            error.HTTPError("https://api.unpaywall.org/v2/10.1234/test?email=private@host.org", 422,
                            "private@host.org", {}, io.BytesIO(b"private@host.org secret-body")),
        ]
        with patch.dict(os.environ, {"OPENALEX_API_KEY": "test-secret-key", "UNPAYWALL_EMAIL": "private@host.org"}, clear=True), \
                patch.object(sources.request, "build_opener", return_value=opener):
            result = sources.lookup_open_access("10.1234/test")
        self.assertEqual([item["status"] for item in result["attempts"]], ["rate_limited", "invalid_request"])
        self.assertEqual([item["http_status"] for item in result["attempts"]], [429, 422])
        for secret in ("test-secret-key", "private@host.org", "secret-body"):
            self.assertNotIn(secret, json.dumps(result))
        self.assertIsNone(opener.open.call_args_list[1].args[0].get_header("Authorization"))

    def test_invalid_arguments_configuration_and_schemas_fail_cleanly(self):
        for query, limit in [("", 1), ("q", True), ("q", 0), ("q", 101), (None, 1), ("q" * 601, 1)]:
            with self.subTest(query=query, limit=limit), self.assertRaises(sources.SourceError):
                sources.search_openalex(query, limit)
        for doi in ("not-doi", "https://evil.test/10.1234/test", "https://doi.org/10.1234/test?token=secret", None):
            with self.subTest(doi=doi), self.assertRaises(sources.SourceError) as caught:
                sources.lookup_open_access(doi)
            self.assertEqual(caught.exception.status, "invalid_request")
        with patch.object(sources, "_request_json", return_value={}), self.assertRaises(sources.SourceError) as caught:
            sources.search_openalex("query", 1)
        self.assertEqual(caught.exception.status, "invalid_response")
        with patch.dict(os.environ, {"UNPAYWALL_EMAIL": "private-invalid"}, clear=True), \
                patch.object(sources, "_request_json", return_value=work(best_oa_location=None)) as read:
            result = sources.lookup_open_access("10.1234/test")
        self.assertEqual(result["attempts"][-1]["status"], "invalid_configuration")
        self.assertNotIn("private-invalid", json.dumps(result))
        self.assertEqual(read.call_count, 1)


if __name__ == "__main__":
    unittest.main()
