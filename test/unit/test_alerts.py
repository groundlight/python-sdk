"""Unit tests for ExperimentalApi's alert methods, with the HTTP transport mocked."""

import json
from datetime import datetime, timezone
from typing import Iterator
from unittest.mock import MagicMock, patch
from uuid import UUID

import pytest
from groundlight import ExperimentalApi
from groundlight_openapi_client.exceptions import ApiException
from groundlight_openapi_client.rest import RESTClientObject
from model import Alert, AlertVerdictEnum, AlertVerdictSourceEnum, BinaryClassificationResult, ImageQuery, Verdict

_FAKE_API_TOKEN = "api_fake_test_token_xx"
_ALERT_ID = "0b6f1d2e-4c1a-4f1e-9a43-6a3f9c2d8e71"
_TRIGGERED_AT = datetime(2026, 11, 16, 14, 3, 12, tzinfo=timezone.utc)
_DECIDED_AT = datetime(2026, 11, 16, 14, 3, 15, tzinfo=timezone.utc)

_ALERT_JSON = {
    "id": _ALERT_ID,
    "triggered_at": "2026-11-16T14:03:12Z",
    "image_query_count": 2,
    "lens_id": "person_down_lens",
    "camera_id": "cam-north-entrance",
    "device_id": "4a1f3c90b27e",
    "created_at": "2026-11-16T14:03:13Z",
}
_VERDICT_JSON = {
    "alert_id": _ALERT_ID,
    "source": "VLM",
    "verdict": "FALSE_ALARM",
    "rationale": "The person is kneeling to tie a shoe.",
    "decided_at": "2026-11-16T14:03:15Z",
    "reviewer": "gpt-5.4",
    "created_at": "2026-11-16T14:03:16Z",
}


@pytest.fixture(name="gl")
def experimental_fixture(monkeypatch) -> Iterator[ExperimentalApi]:
    """Build an ExperimentalApi without live connectivity or token-rotation network calls."""
    monkeypatch.setenv("GROUNDLIGHT_API_TOKEN", _FAKE_API_TOKEN)
    with (
        patch("groundlight.client.TokenManager", return_value=MagicMock()),
        patch.object(ExperimentalApi, "_verify_connectivity", return_value=None),
    ):
        yield ExperimentalApi(endpoint="http://test-server/device-api/")


def _transport(captured: dict, response: dict, status: int = 201):
    """Return a fake RESTClientObject.request that records the request and returns ``response``."""

    def fake_request(self, method, url, **kwargs):  # noqa: ANN001
        captured["method"] = method
        captured["url"] = url
        captured["body"] = kwargs.get("body")
        resp = MagicMock()
        resp.status = status
        resp.reason = "Conflict" if status == 409 else "OK"  # noqa: PLR2004
        resp.data = json.dumps(response).encode()
        resp.getheader = lambda name, default=None: ("application/json" if name.lower() == "content-type" else default)
        resp.getheaders = lambda: {"Content-Type": "application/json"}
        if status >= 400:  # noqa: PLR2004
            raise ApiException(http_resp=resp)
        return resp

    return fake_request


def _create_alert(gl: ExperimentalApi, **overrides) -> Alert:
    """Call create_alert with valid defaults, overridden by ``overrides``."""
    kwargs = {
        "alert_id": _ALERT_ID,
        "triggered_at": _TRIGGERED_AT,
        "image_query_count": 2,
        "lens_id": "person_down_lens",
        "camera_id": "cam-north-entrance",
        "device_id": "4a1f3c90b27e",
        **overrides,
    }
    return gl.create_alert(**kwargs)


def _add_verdict(gl: ExperimentalApi, **overrides) -> Verdict:
    """Call add_alert_verdict with valid defaults, overridden by ``overrides``."""
    kwargs = {
        "alert": _ALERT_ID,
        "source": AlertVerdictSourceEnum.VLM,
        "verdict": AlertVerdictEnum.FALSE_ALARM,
        "decided_at": _DECIDED_AT,
        **overrides,
    }
    return gl.add_alert_verdict(**kwargs)


def test_create_alert_sends_body_and_returns_alert(gl: ExperimentalApi):
    captured: dict = {}
    with patch.object(RESTClientObject, "request", _transport(captured, _ALERT_JSON)):
        alert = _create_alert(gl, alert_id=UUID(_ALERT_ID))

    assert captured["method"] == "POST"
    assert captured["url"].endswith("/device-api/v1/alerts")
    assert captured["body"] == {
        "id": _ALERT_ID,
        "triggered_at": "2026-11-16T14:03:12+00:00",
        "image_query_count": 2,
        "lens_id": "person_down_lens",
        "camera_id": "cam-north-entrance",
        "device_id": "4a1f3c90b27e",
    }
    assert isinstance(alert, Alert)
    assert alert.id == UUID(_ALERT_ID)
    assert alert.triggered_at == _TRIGGERED_AT


def test_create_alert_returns_existing_alert_on_200(gl: ExperimentalApi):
    with patch.object(RESTClientObject, "request", _transport({}, _ALERT_JSON, status=200)):
        assert _create_alert(gl).id == UUID(_ALERT_ID)


def test_create_alert_conflict_raises_api_exception(gl: ExperimentalApi):
    with patch.object(RESTClientObject, "request", _transport({}, {"detail": "conflict"}, status=409)):
        with pytest.raises(ApiException) as exc_info:
            _create_alert(gl)
    assert exc_info.value.status == 409  # noqa: PLR2004


def test_create_alert_rejects_naive_datetime(gl: ExperimentalApi):
    with pytest.raises(ValueError, match="triggered_at must be timezone-aware"):
        _create_alert(gl, triggered_at=datetime(2026, 11, 16, 14, 3, 12))


def test_create_alert_rejects_non_uuid_id(gl: ExperimentalApi):
    with pytest.raises(ValueError):
        _create_alert(gl, alert_id="alert-1")


def test_add_alert_verdict_sends_enums_and_returns_verdict(gl: ExperimentalApi):
    captured: dict = {}
    with patch.object(RESTClientObject, "request", _transport(captured, _VERDICT_JSON)):
        verdict = _add_verdict(gl, rationale="The person is kneeling to tie a shoe.", reviewer="gpt-5.4")

    assert captured["method"] == "POST"
    assert captured["url"].endswith(f"/device-api/v1/alerts/{_ALERT_ID}/verdicts")
    assert captured["body"] == {
        "source": "VLM",
        "verdict": "FALSE_ALARM",
        "decided_at": "2026-11-16T14:03:15+00:00",
        "rationale": "The person is kneeling to tie a shoe.",
        "reviewer": "gpt-5.4",
    }
    assert isinstance(verdict, Verdict)
    assert verdict.source is AlertVerdictSourceEnum.VLM
    assert verdict.verdict is AlertVerdictEnum.FALSE_ALARM


def test_add_alert_verdict_accepts_strings_and_alert_object(gl: ExperimentalApi):
    with patch.object(RESTClientObject, "request", _transport({}, _ALERT_JSON)):
        alert = _create_alert(gl)
    captured: dict = {}
    with patch.object(RESTClientObject, "request", _transport(captured, _VERDICT_JSON)):
        _add_verdict(gl, alert=alert, source="VLM", verdict="CONFIRMED")

    assert captured["url"].endswith(f"/v1/alerts/{_ALERT_ID}/verdicts")
    assert captured["body"] == {"source": "VLM", "verdict": "CONFIRMED", "decided_at": "2026-11-16T14:03:15+00:00"}


@pytest.mark.parametrize("overrides", [{"source": "OPERATOR"}, {"verdict": "MAYBE"}, {"alert": "alert-1"}])
def test_add_alert_verdict_rejects_invalid_values(gl: ExperimentalApi, overrides: dict):
    with pytest.raises(ValueError):
        _add_verdict(gl, **overrides)


def test_add_alert_verdict_rejects_naive_datetime(gl: ExperimentalApi):
    with pytest.raises(ValueError, match="decided_at must be timezone-aware"):
        _add_verdict(gl, decided_at=datetime(2026, 11, 16, 14, 3, 15))


_DETECTOR_ID = "det_edge"
_IMAGE_PATH = "test/assets/dog.jpeg"
_ROI = {
    "label": "person",
    "score": 0.8,
    "geometry": {"left": 0.1, "top": 0.1, "right": 0.5, "bottom": 0.5, "x": 0.3, "y": 0.3},
}


def _image_query(iq_id: str, result: dict | None, result_type: str = "binary_classification", rois=None) -> ImageQuery:
    """Build an ImageQuery on _DETECTOR_ID with the given result."""
    return ImageQuery.model_validate({
        "metadata": None,
        "id": iq_id,
        "type": "image_query",
        "created_at": "2026-11-16T14:03:12Z",
        "query": "Is there a person?",
        "detector_id": _DETECTOR_ID,
        "result_type": result_type,
        "result": result,
        "patience_time": 30.0,
        "confidence_threshold": 0.9,
        "rois": rois,
        "text": None,
    })


def _edge_iq(**result_overrides) -> ImageQuery:
    """Build a binary edge ImageQuery whose result is overridden by ``result_overrides``."""
    result = {"label": "YES", "confidence": 0.95, "from_edge": True, "model_binary_id": "mlb_edge", **result_overrides}
    return _image_query("iq_edge", result)


_CLOUD_IQ_JSON = _image_query("iq_cloud", None).model_dump(mode="json")


def test_submit_alert_image_query_attaches_then_adds_edge_label(gl: ExperimentalApi):
    captured: dict = {}

    def fake_request(self, method, url, **kwargs):  # noqa: ANN001
        captured.update(method=method, url=url, query_params=kwargs.get("query_params"), body=kwargs.get("body"))
        return _transport({}, _CLOUD_IQ_JSON)(self, method, url)

    with (
        patch.object(RESTClientObject, "request", fake_request),
        patch.object(gl.labels_api, "create_label") as create_label,
    ):
        cloud_iq = gl.submit_alert_image_query(_ALERT_ID, _edge_iq(), index=1, image=_IMAGE_PATH)

    assert captured["method"] == "POST"
    assert captured["url"].endswith(f"/device-api/v1/alerts/{_ALERT_ID}/image-queries")
    assert dict(captured["query_params"]) == {"detector_id": _DETECTOR_ID, "index": 1}
    assert captured["body"]
    assert cloud_iq.id == "iq_cloud"
    request = create_label.call_args.args[0]
    assert request.image_query_id == "iq_cloud"
    assert request.from_edge is True
    assert request.label == "YES"
    assert request.confidence == 0.95  # noqa: PLR2004
    assert request.model_binary_id == "mlb_edge"
    assert request.rois is None


def test_submit_alert_image_query_sends_count_and_rois(gl: ExperimentalApi):
    edge_iq = _image_query(
        "iq_edge",
        {"count": 2, "confidence": 0.9, "from_edge": True, "model_binary_id": "mlb_edge"},
        result_type="counting",
        rois=[_ROI, _ROI],
    )
    with (
        patch.object(gl.alerts_api, "submit_alert_image_query", return_value=MagicMock(to_dict=lambda: _CLOUD_IQ_JSON)),
        patch.object(gl.labels_api, "create_label") as create_label,
    ):
        gl.submit_alert_image_query(_ALERT_ID, edge_iq, index=0, image=_IMAGE_PATH)

    request = create_label.call_args.args[0]
    assert request.label == "2"
    assert [roi.score for roi in request.rois] == [0.8, 0.8]


@pytest.mark.parametrize(
    "result_type, label, rois, expected_rois",
    [
        ("bounding_box", "BOUNDING_BOX", [_ROI], 1),
        ("bounding_box", "NO_OBJECTS", None, 0),
        ("multi_classification", "cat", None, None),
    ],
)
def test_submit_alert_image_query_uses_top_level_result_type(
    gl: ExperimentalApi, result_type, label, rois, expected_rois
):
    edge_iq = _image_query(
        "iq_edge",
        {"label": label, "confidence": 0.9, "from_edge": True, "model_binary_id": "mlb_edge"},
        result_type=result_type,
        rois=rois,
    )
    assert isinstance(edge_iq.result, BinaryClassificationResult)
    with (
        patch.object(gl.alerts_api, "submit_alert_image_query", return_value=MagicMock(to_dict=lambda: _CLOUD_IQ_JSON)),
        patch.object(gl.labels_api, "create_label") as create_label,
    ):
        gl.submit_alert_image_query(_ALERT_ID, edge_iq, index=0, image=_IMAGE_PATH)

    request = create_label.call_args.args[0]
    assert request.label == label
    assert (None if request.rois is None else len(request.rois)) == expected_rois


def test_submit_alert_image_query_records_a_null_model_binary_id(gl: ExperimentalApi):
    with (
        patch.object(gl.alerts_api, "submit_alert_image_query", return_value=MagicMock(to_dict=lambda: _CLOUD_IQ_JSON)),
        patch.object(gl.labels_api, "create_label") as create_label,
    ):
        gl.submit_alert_image_query(_ALERT_ID, _edge_iq(model_binary_id=None), index=0, image=_IMAGE_PATH)

    assert create_label.call_args.args[0].model_binary_id is None


def test_submit_alert_image_query_accepts_alert_object(gl: ExperimentalApi):
    alert = Alert.model_validate(_ALERT_JSON)
    with (
        patch.object(
            gl.alerts_api, "submit_alert_image_query", return_value=MagicMock(to_dict=lambda: _CLOUD_IQ_JSON)
        ) as attach,
        patch.object(gl.labels_api, "create_label"),
    ):
        gl.submit_alert_image_query(alert, _edge_iq(), index=0, image=_IMAGE_PATH)
    assert attach.call_args.args[:3] == (_ALERT_ID, _DETECTOR_ID, 0)


def test_submit_alert_image_query_treats_existing_edge_label_as_success(gl: ExperimentalApi):
    conflict = ApiException(status=409, reason="Conflict")
    with (
        patch.object(gl.alerts_api, "submit_alert_image_query", return_value=MagicMock(to_dict=lambda: _CLOUD_IQ_JSON)),
        patch.object(gl.labels_api, "create_label", side_effect=conflict),
    ):
        assert gl.submit_alert_image_query(_ALERT_ID, _edge_iq(), index=0, image=_IMAGE_PATH).id == "iq_cloud"


def test_submit_alert_image_query_raises_other_edge_label_errors(gl: ExperimentalApi):
    with (
        patch.object(gl.alerts_api, "submit_alert_image_query", return_value=MagicMock(to_dict=lambda: _CLOUD_IQ_JSON)),
        patch.object(gl.labels_api, "create_label", side_effect=ApiException(status=500, reason="Server Error")),
    ):
        with pytest.raises(ApiException) as exc_info:
            gl.submit_alert_image_query(_ALERT_ID, _edge_iq(), index=0, image=_IMAGE_PATH)
    assert exc_info.value.status == 500  # noqa: PLR2004


def test_submit_alert_image_query_raises_attach_errors(gl: ExperimentalApi):
    with patch.object(RESTClientObject, "request", _transport({}, {"detail": "conflict"}, status=409)):
        with pytest.raises(ApiException) as exc_info:
            gl.submit_alert_image_query(_ALERT_ID, _edge_iq(), index=0, image=_IMAGE_PATH)
    assert exc_info.value.status == 409  # noqa: PLR2004


@pytest.mark.parametrize(
    "edge_iq, message",
    [
        (_image_query("iq_edge", None), "has no result"),
        (_edge_iq(from_edge=False), "was not answered by an edge model"),
        (_edge_iq(from_edge=None), "was not answered by an edge model"),
        (_edge_iq(confidence=None), "has no result.confidence"),
        (
            _image_query(
                "iq_edge",
                {"count": None, "confidence": 0.9, "from_edge": True, "model_binary_id": "mlb_edge"},
                result_type="counting",
            ),
            "has no result.count",
        ),
    ],
)
def test_submit_alert_image_query_rejects_edge_iq_without_edge_answer(gl: ExperimentalApi, edge_iq, message):
    with patch.object(gl.alerts_api, "submit_alert_image_query") as attach:
        with pytest.raises(ValueError, match=message):
            gl.submit_alert_image_query(_ALERT_ID, edge_iq, index=0, image=_IMAGE_PATH)
    attach.assert_not_called()


def test_submit_alert_image_query_rejects_non_uuid_alert(gl: ExperimentalApi):
    with pytest.raises(ValueError):
        gl.submit_alert_image_query("alert-1", _edge_iq(), index=0, image=_IMAGE_PATH)
