# pylint: disable=too-many-lines
"""
experimental_api.py

This module is part of our evolving SDK. While these functions are designed to provide valuable functionality to enhance
your projects, it's important to note that they are considered unstable. This means they may undergo significant
modifications or potentially be removed in future releases, which could lead to breaking changes in your applications.
"""

from datetime import datetime
from http import HTTPStatus
from io import BufferedReader, BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional, Union
from urllib.parse import urlparse, urlunparse
from uuid import UUID

import requests
from groundlight_openapi_client.api.alerts_api import AlertsApi
from groundlight_openapi_client.api.detector_groups_api import DetectorGroupsApi
from groundlight_openapi_client.api.detector_reset_api import DetectorResetApi
from groundlight_openapi_client.api.edge_api import EdgeApi
from groundlight_openapi_client.api.notes_api import NotesApi
from groundlight_openapi_client.api.priming_groups_api import PrimingGroupsApi
from groundlight_openapi_client.api.synthetic_images_api import SyntheticImagesApi
from groundlight_openapi_client.api.vlm_verifications_api import VlmVerificationsApi
from groundlight_openapi_client.exceptions import ApiException, NotFoundException
from groundlight_openapi_client.model.alert_creation_input_request import AlertCreationInputRequest
from groundlight_openapi_client.model.alert_verdict_enum import AlertVerdictEnum as OpenApiAlertVerdictEnum
from groundlight_openapi_client.model.b_box_geometry_request import BBoxGeometryRequest
from groundlight_openapi_client.model.label_value_request import LabelValueRequest
from groundlight_openapi_client.model.patched_detector_request import PatchedDetectorRequest
from groundlight_openapi_client.model.priming_group_creation_input_request import PrimingGroupCreationInputRequest
from groundlight_openapi_client.model.roi_request import ROIRequest
from groundlight_openapi_client.model.text_mode_configuration import TextModeConfiguration
from groundlight_openapi_client.model.verdict_creation_input_request import VerdictCreationInputRequest
from model import (
    ROI,
    Alert,
    AlertVerdictEnum,
    AlertVerdictSourceEnum,
    Detector,
    EdgeModelInfo,
    ImageQuery,
    ModeEnum,
    PaginatedMLPipelineList,
    PaginatedPrimingGroupList,
    PrimingGroup,
    ResultTypeEnum,
    Verdict,
    VlmVerification,
)
from urllib3.response import HTTPResponse
from urllib3.util.retry import Retry

from groundlight.binary_labels import Label
from groundlight.edge.api import EdgeEndpointApi
from groundlight.encodings import url_encode_dict
from groundlight.images import (
    ByteStreamWrapper,
    detect_image_content_type,
    parse_supported_image_types,
    shrink_image_if_needed,
)
from groundlight.internalapi import NotFoundError, _generate_request_id
from groundlight.optional_imports import Image, np
from groundlight.synthetic_images import (
    DEFAULT_SYNTHETIC_IMAGE_CONNECT_TIMEOUT,
    DEFAULT_SYNTHETIC_IMAGE_READ_TIMEOUT,
    MAX_SYNTHETIC_IMAGE_BYTES,
    SyntheticImageResult,
)

from .client import DEFAULT_REQUEST_TIMEOUT, Groundlight, GroundlightClientError

# Maximum number of media items accepted by ask_vlm_verify (mirrors the server's limit).
MAX_VLM_MEDIA_ITEMS = 8


class ExperimentalApi(Groundlight):  # pylint: disable=too-many-public-methods,too-many-instance-attributes
    def __init__(  # noqa: PLR0913  # pylint: disable=too-many-arguments
        self,
        endpoint: Union[str, None] = None,
        api_token: Union[str, None] = None,
        disable_tls_verification: Optional[bool] = None,
        http_transport_retries: Optional[Union[int, Retry]] = None,
        enable_token_rotation: bool = True,
        token_dir: Optional[Union[str, Path]] = None,
        shrink_oversized_images: Optional[bool] = None,
    ):
        """
        Constructs an experimental Groundlight client.

        This client extends the base Groundlight client with additional experimental functionality that is still in
        development. Note that experimental features may undergo significant changes or be removed in future releases.

        **Example usage**::

            from groundlight import ExperimentalApi

            # Create an experimental API client
            gl = ExperimentalApi()

            # Create a detector group
            group = gl.create_detector_group(
                name="Security Detectors",
                description="Detectors monitoring security-related conditions",
                detectors=["door_detector", "motion_detector"]
            )

        :param endpoint: Optional custom API endpoint URL. If not specified, uses the default Groundlight endpoint.
        :param api_token: Authentication token for API access. If not provided, will attempt to read from
                the "GROUNDLIGHT_API_TOKEN" environment variable.
        :param disable_tls_verification: If True, disables SSL/TLS certificate verification for API calls.
                When not specified, checks the "DISABLE_TLS_VERIFY" environment variable (1=disable, 0=enable).
                Certificate verification is enabled by default.

                Warning: Only disable verification when connecting to a Groundlight Edge Endpoint using
                self-signed certificates. For security, always keep verification enabled when using the
                Groundlight cloud service.
        :param http_transport_retries: Overrides urllib3 `PoolManager` retry policy for HTTP/HTTPS (forwarded to
                `Configuration.retries`). Not the same as SDK 5xx retries handled by `RequestsRetryDecorator`.
        :param enable_token_rotation: If True (default), automatically rotate tokens whose identity has a
                non-null Token TTL.
        :param token_dir: Optional directory for the rotating-token cache. If not provided, uses the
                "GROUNDLIGHT_TOKEN_DIR" environment variable when set, otherwise a platform default.
        :param shrink_oversized_images: If True, downscale and re-encode an image whose
                encoded size is over the upload limit before sending it. If False, send the image unchanged.
                When not specified, checks the "GROUNDLIGHT_SHRINK_OVERSIZED_IMAGES" environment variable
                (1=shrink, 0=send unchanged). An explicit True or False overrides the environment variable.
        """
        super().__init__(
            endpoint=endpoint,
            api_token=api_token,
            disable_tls_verification=disable_tls_verification,
            http_transport_retries=http_transport_retries,
            enable_token_rotation=enable_token_rotation,
            token_dir=token_dir,
            shrink_oversized_images=shrink_oversized_images,
        )
        self.notes_api = NotesApi(self.api_client)
        self.detector_group_api = DetectorGroupsApi(self.api_client)
        self.detector_reset_api = DetectorResetApi(self.api_client)
        self.priming_groups_api = PrimingGroupsApi(self.api_client)
        self.vlm_verifications_api = VlmVerificationsApi(self.api_client)
        self.synthetic_images_api = SyntheticImagesApi(self.api_client)
        self.alerts_api = AlertsApi(self.api_client)

        # API client for fetching Edge models
        self._edge_model_download_api = EdgeApi(self.api_client)

        # API client for interacting with the EdgeEndpoint (getting/setting configuration, etc.)
        self.edge = EdgeEndpointApi(self)

    def get_notes(self, detector: Union[str, Detector]) -> Dict[str, Any]:
        """
        Retrieves all notes associated with a detector.

        **Example usage**::

            gl = ExperimentalApi()

            detector = gl.get_detector("det_123")
            notes = gl.get_notes(detector)
            # notes = {
            #     "CUSTOMER": ["Customer note 1", "Customer note 2"],
            #     "GL": ["Groundlight note 1"]
            # }

        :param detector: The detector object or ID string to retrieve notes for

        :return: A dictionary containing notes organized by source ("CUSTOMER" or "GL"),
            where each source maps to a list of note strings
        """
        det_id = detector.id if isinstance(detector, Detector) else detector
        return self.notes_api.get_notes(det_id)

    def create_note(
        self,
        detector: Union[str, Detector],
        note: str,
        image: Union[str, bytes, Image.Image, BytesIO, BufferedReader, np.ndarray, None] = None,
        is_pinned: bool = False,
    ) -> None:
        """
        Adds a note to a given detector.

        **Example usage**::

            gl = ExperimentalApi()

            detector = gl.get_detector("det_123")
            gl.create_note(detector, "Please label doors that are slightly ajar as 'YES'")

            # With an image attachment
            gl.create_note(
                detector,
                "Door that is slightly ajar and should be labeled 'YES'",
                image="path/to/image.jpg"
            )

        :param detector: The detector object or detector ID string to add the note to
        :param note: The text content of the note to add
        :param image: Optional image to attach to the note.
        """
        det_id = detector.id if isinstance(detector, Detector) else detector

        # Initialize img_bytes to None
        img_bytes = None
        if image is not None:
            img_bytes = parse_supported_image_types(image)

        # TODO: The openapi generator doesn't handle file submissions well at the moment, so we manually implement this
        # kwargs = {"image": img_bytes}
        # self.notes_api.create_note(det_id, note, **kwargs)
        url = f"{self.endpoint}/v1/notes"
        files = {"image": ("image.jpg", img_bytes, "image/jpeg")} if img_bytes is not None else None
        data = {
            "content": note,
            "is_pinned": is_pinned,
        }
        params = {"detector_id": det_id}
        headers = {"x-api-token": self.configuration.api_key["ApiToken"]}

        response = requests.post(url, headers=headers, data=data, files=files, params=params)  # type: ignore
        response.raise_for_status()  # Raise an exception for error status codes

    def add_edge_label(  # noqa: PLR0913 # pylint: disable=too-many-arguments
        self,
        image_query: Union[ImageQuery, str],
        label: Union[Label, int, str],
        confidence: float,
        model_binary_id: Optional[str],
        rois: Optional[List[ROI]] = None,
    ) -> None:
        """
        Record the answer an edge model gave for an image query. Unlike `add_label`, this is not ground truth:
        edge labels are never used for training, and any cloud or customer label outranks them. An image query
        can have only one edge label; adding a second raises an `ApiException` with status 409.

        The edge model's answer comes from an Edge Endpoint, and the label goes on the cloud image query for the
        same image. Pass the cloud image query, not the one the Edge Endpoint returned. This is for callers that
        escalate to the cloud themselves, with the detector's edge config set to ``always_return_edge_prediction``
        and ``disable_cloud_escalation``.

        **Example usage**::

            gl_edge = Groundlight(endpoint="https://localhost:30143", disable_tls_verification=True)
            gl_cloud = ExperimentalApi()

            iq_edge = gl_edge.ask_ml(detector_id, image)
            if iq_edge.result.confidence < iq_edge.confidence_threshold:
                iq_cloud = gl_cloud.ask_async(detector_id, image)
                gl_cloud.add_edge_label(
                    iq_cloud,
                    iq_edge.result.label,
                    confidence=iq_edge.result.confidence,
                    model_binary_id=iq_edge.result.model_binary_id,
                )

            # On a count detector, pass ``iq_edge.result.count`` as the label, along with the edge model's ROIs,
            # which carry its scores: ``rois=iq_edge.rois or []``. Bounding box detectors also need ROIs. An empty
            # list means the model found nothing.

        :param image_query: The cloud ImageQuery, or its ID string starting with ``iq_``.
        :param label: The edge model's answer, in the same form `add_label` takes.
        :param confidence: The edge model's confidence in its answer, from 0 to 1.
        :param model_binary_id: ID of the edge model binary that gave the answer. Edge Endpoints return it as
                                ``result.model_binary_id``. Pass None explicitly when the edge model has no
                                trained binary yet and ran its pipeline config alone.
        :param rois: The edge model's ROIs. Required for bounding box and count detectors, where an empty list
                     means nothing was found. Must be None for other detectors; an empty list is rejected.

        :return: None
        """
        # NOTE: bool is a subclass of int
        if type(label) == int:  # noqa: E721 pylint: disable=unidiomatic-typecheck
            label = str(label)
        elif not isinstance(label, (str, Label)):
            raise TypeError("label must be a string or integer")

        image_query_id = image_query.id if isinstance(image_query, ImageQuery) else str(image_query)
        if not image_query_id.startswith("iq_"):
            raise ValueError(f"Invalid image query id {image_query_id}")

        roi_requests = (
            None
            if rois is None
            else [
                ROIRequest(label=roi.label, score=roi.score, geometry=BBoxGeometryRequest(**roi.geometry.dict()))
                for roi in rois
            ]
        )
        request_params = LabelValueRequest(
            label=label,
            image_query_id=image_query_id,
            from_edge=True,
            confidence=confidence,
            model_binary_id=model_binary_id,
            rois=roi_requests,
        )
        self.labels_api.create_label(request_params)

    def ask_vlm_verify(  # pylint: disable=too-many-locals
        self,
        media: Union[
            np.ndarray,
            str,
            bytes,
            Image.Image,
            BytesIO,
            BufferedReader,
            List[Union[np.ndarray, str, bytes, Image.Image, BytesIO, BufferedReader]],
        ],
        query: str,
        model_id: Optional[str] = None,
        timeout: float = DEFAULT_REQUEST_TIMEOUT,
    ) -> VlmVerification:
        """Verify one or more images against a natural-language query using a cloud VLM.

        Calls the Groundlight ``POST /v1/vlm-verifications`` endpoint. The VLM runs in the
        Groundlight cloud (AWS Bedrock) — no local inference. This is intended for verifying
        detections (a structured ``YES`` / ``NO`` / ``UNSURE`` verdict), and each call is
        relatively expensive, so use it deliberately rather than as a general-purpose VLM.

        The server makes no assumptions about what the images are — your ``query`` should
        describe them. Images are presented to the model labeled ``Image 1``, ``Image 2``,
        ... in the order given, so the query can refer to them.

        **Example usage**::

            gl = ExperimentalApi()

            # Single image
            result = gl.ask_vlm_verify(frame, query="Is there a fire in this image?")
            if result.result.verdict == "YES":
                handle_fire()

            # Full frame + cropped ROI — describe each in the query
            result = gl.ask_vlm_verify(
                media=[full_frame, roi_crop],
                query="Image 1 is the full camera frame; image 2 is the cropped region "
                      "a detector flagged. Is there really a fire?",
            )
            print(result.result.confidence, result.result.reasoning, result.cost.total_cost_usd)

        :param media: One image or a list of up to 8 images. Accepted formats per image:

            - filename (string) of a JPEG or PNG file (``".jpg"``, ``".jpeg"``, ``".png"``)
            - raw bytes, BytesIO, or BufferedReader — sent as-is; the server decodes and
              normalises to JPEG regardless of the declared content type, so PNG/WEBP bytes
              all work
            - numpy array (H, W, 3) in BGR order (OpenCV convention) — converted to JPEG
              before sending
            - PIL Image — converted to JPEG before sending

        :param query: Natural-language prompt describing the media and what to verify,
            e.g. ``"Is there a fire visible in the image? Reason step by step."``
        :param model_id: Friendly alias of the VLM to use. Currently only ``"gpt-5.4"`` is
            supported, which is also the default. The server is the source of truth for the
            supported aliases; passing an unrecognised alias returns HTTP 400. Omit to use
            the server default.
        :param timeout: Request timeout in seconds.

        :return: A :class:`VlmVerification` with nested ``result`` (``verdict`` —
            ``"YES"`` / ``"NO"`` / ``"UNSURE"`` — ``confidence``, ``reasoning``) and ``cost``
            (``input_tokens``, ``output_tokens``, ``total_cost_usd``).
        :raises ValueError: If zero or more than ``MAX_VLM_MEDIA_ITEMS`` (8) images are supplied.
        :raises groundlight_openapi_client.exceptions.ApiException: On non-2xx response (400 for
            an invalid model alias or undecodable image bytes; 502 if the upstream VLM is unavailable).
        """
        # Normalise: single image → list
        if not isinstance(media, list):
            media = [media]
        if not media:
            raise ValueError("ask_vlm_verify requires at least one media item.")
        if len(media) > MAX_VLM_MEDIA_ITEMS:
            raise ValueError(f"ask_vlm_verify supports at most {MAX_VLM_MEDIA_ITEMS} media items.")

        # Encode each item to a byte stream. numpy/PIL → JPEG; bytes/BytesIO/BufferedReader →
        # passed through (the server calls ensure_jpeg_format and validates by decoding, so any
        # common image format works). The `.name` gives the generated multipart client a filename
        # and content-type for each `media` part.
        media_files = []
        for i, img in enumerate(media):
            stream = parse_supported_image_types(img)
            stream.name = f"image_{i+1}.jpg"  # one-indexed naming for VLM Verifications API
            media_files.append(stream)

        kwargs: Dict[str, Any] = {"_request_timeout": timeout}
        if model_id:
            kwargs["model_id"] = model_id

        # Use the generated client (same pattern as submit_image_query): it handles the
        # multipart upload, auth, and base URL, then we validate into the pydantic model.
        raw = self.vlm_verifications_api.submit_vlm_verification(media_files, query, **kwargs)
        return VlmVerification.model_validate(raw.to_dict())

    def generate_synthetic_image(
        self,
        image: Union[np.ndarray, str, bytes, Image.Image, BytesIO, BufferedReader],
        lens_type: str,
        lens_config: Union[Dict, str, None] = None,
        timeout: float = DEFAULT_SYNTHETIC_IMAGE_READ_TIMEOUT,
    ) -> SyntheticImageResult:
        """Generate a synthetic training image from a real frame, with ground-truth annotations.

        Calls the Groundlight ``POST /v1/synthetic-images`` endpoint. The image is edited in the
        Groundlight cloud to synthesize an event into it, and comes back with annotations
        describing what was added — so you can build training data for a rare event without
        waiting for it to happen.

        ``lens_type`` selects which kind of event to synthesize. The returned ``label`` is the
        lens-level binary verdict (``"YES"`` / ``"NO"``) for the generated image, and ``rois``
        describes every detected object, including ones already present in the original frame.
        ``added_roi_index`` points at the one this call inserted.

        Nothing is persisted server-side — the generated image is returned inline and never
        stored, so save it yourself if you want to keep it.

        Generation is slow and holds the connection open while it runs. An HTTP 503 means the
        generation service is at capacity rather than broken, so the call is worth retrying.

        Source images larger than 10MiB are rejected, and are rejected locally before being
        uploaded. Note this differs from :meth:`submit_image_query`, which silently downscales
        a large image: here the image is the source material for generation, so it is sent at
        full resolution and an oversized one is an error rather than something to shrink.

        Requires synthetic image generation to be enabled on your account.

        **Example usage**::

            gl = ExperimentalApi()

            result = gl.generate_synthetic_image("camera_frame.jpg", lens_type="fence_climbing")
            print(result.label, result.width, result.height)

            # result.image is decoded PNG bytes, ready to write out
            with open("synthetic.png", "wb") as f:
                f.write(result.image)

            # Train a binary detector on the generated frame, keeping the generation details
            # alongside the image query.
            iq = gl.submit_image_query(
                binary_detector, result.image, wait=0, metadata=result.metadata
            )
            gl.add_label(iq, label=result.label)

            # The ROIs describe where the objects are, which suits a bounding box detector.
            # That is a separate image query, and the binary label above does not apply to it.
            bbox_iq = gl.submit_image_query(
                bbox_detector, result.image, wait=0, metadata=result.metadata
            )
            gl.add_label(bbox_iq, label="BOUNDING_BOX", rois=result.rois)

        :param image: The source frame. Accepted formats:

            - filename (string) of a JPEG or PNG file (``".jpg"``, ``".jpeg"``, ``".png"``) —
              PNG files are re-encoded to JPEG before sending
            - raw bytes, BytesIO, or BufferedReader — sent as-is, with the ``Content-Type``
              taken from the leading bytes. Only JPEG and PNG are accepted here; unlike
              :meth:`ask_vlm_verify`, other formats are rejected locally rather than being
              normalised by the server.
            - numpy array (H, W, 3) in BGR order (OpenCV convention) — converted to JPEG
            - PIL Image — converted to JPEG

        :param lens_type: Which lens to generate the image for, e.g. ``"fence_climbing"``. The
            server owns the lens vocabulary and is the source of truth for what is supported;
            an unrecognised value returns HTTP 400.
        :param lens_config: A dictionary or JSON string of lens-specific settings. Which
            settings are meaningful depends on the lens.
        :param timeout: How long to wait for the generated image, in seconds. This is the time
            spent waiting for a response, and does not include uploading the source image, so a
            large frame on a slow connection does not eat into it. Raise it if generation is
            slower than the default allows.

        :return: A ``SyntheticImageResult`` with the generated image as decoded PNG ``bytes`` in
            ``image``, plus ``id`` — the correlation id for this generation, worth quoting in a
            support request about a bad result — and ``width``, ``height``, ``label``, ``rois``,
            ``added_roi_index``, and ``metadata``.
        :raises ValueError: If the source image is empty, larger than 10MiB, is neither JPEG nor
            PNG, or is a filename whose extension is unsupported; or if ``lens_config`` is too
            large to encode. Also raised, as a :class:`pydantic.ValidationError`, if the server
            returns a response that does not match the documented shape — including an image
            that is empty or not decodable.
        :raises TypeError: If ``image`` is not one of the supported types, or if ``lens_config`` is
            neither a dictionary nor a JSON string.
        :raises groundlight_openapi_client.exceptions.ApiException: On non-2xx response (400 for an
            unknown ``lens_type`` or an image the server cannot decode, 403 if your account does not
            have synthetic image access, 503 if the generation service is at capacity).
        """
        stream = parse_supported_image_types(image)
        image_bytes = stream.getvalue()
        if not image_bytes:
            raise ValueError("generate_synthetic_image requires a non-empty image.")
        if len(image_bytes) > MAX_SYNTHETIC_IMAGE_BYTES:
            # Checked before sending so an oversized frame fails immediately instead of
            # uploading in full against the generation timeout only to be rejected. Not
            # shrunk the way submit_image_query shrinks its input: this image is the source
            # material for generation, so downscaling it would quietly degrade the result.
            raise ValueError(
                f"generate_synthetic_image requires an image of at most {MAX_SYNTHETIC_IMAGE_BYTES} bytes,"
                f" but got {len(image_bytes)} bytes.",
            )

        kwargs: Dict[str, Any] = {
            "body": stream,
            # The image is the whole request body, so Content-Type is the only signal the
            # server has for decoding it. Without this the generated client declares
            # image/jpeg for every request, mislabeling PNG bytes.
            "_content_type": detect_image_content_type(image_bytes),
            # A (connect, read) pair rather than a scalar: the generated client turns a scalar
            # into a total budget, which would charge uploading the source frame against the
            # time allowed for generation.
            "_request_timeout": (DEFAULT_SYNTHETIC_IMAGE_CONNECT_TIMEOUT, timeout),
        }
        if lens_config is not None:
            kwargs["lens_config"] = url_encode_dict(lens_config, name="lens_config", size_limit_bytes=1024)

        raw = self.synthetic_images_api.generate_synthetic_image(lens_type, **kwargs)
        return SyntheticImageResult.model_validate(raw.to_dict())

    def reset_detector(self, detector: Union[str, Detector]) -> None:
        """
        Removes all image queries and training data for the given detector. This effectively resets
        the detector to its initial state, allowing you to start fresh with new training data.

        .. warning::
            This operation cannot be undone. All image queries and training data will be deleted.

        **Example usage**::

            gl = ExperimentalApi()

            # Using a detector object
            detector = gl.get_detector("det_abc123")
            gl.reset_detector(detector)

            # Using a detector ID string directly
            gl.reset_detector("det_abc123")

        :param detector: Either a Detector object or a detector ID string starting with ``det_``.
                       The detector whose data should be reset.

        :return: None
        """
        if isinstance(detector, Detector):
            detector = detector.id
        self.detector_reset_api.reset_detector(detector)

    def update_detector_name(self, detector: Union[str, Detector], name: str) -> None:
        """
        Updates the name of the given detector

        **Example usage**::

            gl = ExperimentalApi()

            # Using a detector object
            detector = gl.get_detector("det_abc123")
            gl.update_detector_name(detector, "new_detector_name")

            # Using a detector ID string directly
            gl.update_detector_name("det_abc123", "new_detector_name")

        :param detector: Either a Detector object or a detector ID string starting with ``det_``.
                       The detector whose name should be updated.
        :param name: The new name to assign to the detector

        :return: None
        """
        if isinstance(detector, Detector):
            detector = detector.id
        self.detectors_api.update_detector(detector, patched_detector_request=PatchedDetectorRequest(name=name))

    def create_text_recognition_detector(  # noqa: PLR0913 # pylint: disable=too-many-arguments, too-many-locals
        self,
        name: str,
        query: str,
        *,
        group_name: Optional[str] = None,
        confidence_threshold: Optional[float] = None,
        patience_time: Optional[float] = None,
        pipeline_config: Optional[str] = None,
        edge_pipeline_config: Optional[str] = None,
        metadata: Union[dict, str, None] = None,
        priming_group_id: Optional[str] = None,
    ) -> Detector:
        """
        Creates a text recognition detector that can read specified spans of text from images.

        **Example usage**::

            gl = ExperimentalApi()

            # Create a text recognition detector
            detector = gl.create_text_recognition_detector(
                name="date_and_time_detector",
                query="Read the date and time from the bottom left corner of the image.",
            )

        :param name: A short, descriptive name for the detector.
        :param query: A question about the object to detect in the image.
        :param group_name: Optional name of a group to organize related detectors together.
        :param confidence_threshold: A value that sets the minimum confidence level required for the ML model's
                            predictions. If confidence is below this threshold, the query may be sent for human review.
        :param patience_time: The maximum time in seconds that Groundlight will attempt to generate a
                            confident prediction before falling back to human review. Defaults to 30 seconds.
        :param pipeline_config: Advanced usage only. Configuration string needed to instantiate a specific
                              prediction pipeline for this detector.
        :param edge_pipeline_config: Advanced usage only. Configuration for the edge inference pipeline.
                              If not specified, the mode's default edge pipeline is used.
        :param metadata: A dictionary or JSON string containing custom key/value pairs to associate with
                        the detector (limited to 1KB). This metadata can be used to store additional
                        information like location, purpose, or related system IDs. You can retrieve this
                        metadata later by calling `get_detector()`.
        :param priming_group_id: Optional ID of an existing PrimingGroup to associate with this detector.
                        You can create a PrimingGroup using the ExperimentalApi's create_priming_group method.

        :return: The created Detector object
        """

        detector_creation_input = self._prep_create_detector(
            name=name,
            query=query,
            group_name=group_name,
            confidence_threshold=confidence_threshold,
            patience_time=patience_time,
            pipeline_config=pipeline_config,
            edge_pipeline_config=edge_pipeline_config,
            metadata=metadata,
            priming_group_id=priming_group_id,
        )
        detector_creation_input.mode = ModeEnum.TEXT
        mode_config = TextModeConfiguration()

        detector_creation_input.mode_configuration = mode_config
        obj = self.detectors_api.create_detector(detector_creation_input, _request_timeout=DEFAULT_REQUEST_TIMEOUT)
        return Detector.model_validate(obj.to_dict())

    def _download_mlbinary_url(self, detector: Union[str, Detector]) -> EdgeModelInfo:
        """
        Gets a temporary presigned URL to download the model binaries for the given detector, along
        with relevant metadata
        """
        if isinstance(detector, Detector):
            detector = detector.id
        obj = self._edge_model_download_api.get_model_urls(detector)
        return EdgeModelInfo.model_validate(obj.to_dict())

    def download_mlbinary(self, detector: Union[str, Detector], output_dir: str) -> None:
        """
        Downloads the model binary files for the given detector to the specified output path.

        **Example usage**::

            gl = ExperimentalApi()

            # Download the model binary for a detector
            detector = gl.get_detector("det_abc123")
            gl.download_mlbinary(detector, "path/to/output/model.bin")

        :param detector: The detector object or detector ID string to download the model binary for.
        :param output_path: The path to save the model binary file to.

        :return: None
        """

        def _download_and_save(url: str, output_path: str) -> bytes:
            try:
                response = requests.get(url, timeout=10)
            except Exception as e:
                raise GroundlightClientError(f"Failed to retrieve data from {url}.") from e
            with open(output_path, "wb") as file:
                file.write(response.content)
            return response.content

        if isinstance(detector, Detector):
            detector = detector.id
        edge_model_info = self._download_mlbinary_url(detector)
        _download_and_save(edge_model_info.model_binary_url, Path(output_dir) / edge_model_info.model_binary_id)
        _download_and_save(
            edge_model_info.oodd_model_binary_url, Path(output_dir) / edge_model_info.oodd_model_binary_id
        )

    def get_detector_evaluation(self, detector: Union[str, Detector]) -> dict:
        """
        Get a specific evaluation for a detector

        :param detector: the detector to get the evaluation for

        :return: a dictionary containing the evaluation results
        """
        if isinstance(detector, Detector):
            detector = detector.id
        obj = self.detectors_api.get_detector_evaluation(detector)
        return obj.to_dict()

    def get_detector_metrics(self, detector: Union[str, Detector]) -> dict:
        """
        Get the metrics for a detector

        :param detector: the detector to get the metrics for

        :return: a dictionary containing the metrics for the detector
        """
        if isinstance(detector, Detector):
            detector = detector.id
        obj = self.detectors_api.get_detector_metrics(detector)
        return obj.to_dict()

    def get_raw_headers(self) -> dict:
        """
        Get the raw headers for the current API client

        :return: a dictionary containing the raw headers
        """
        headers = {}
        # see generated/groundlight_openapi_client/api_client.py update_params_for_auth
        headers["x-api-token"] = self.api_client.configuration.api_key["ApiToken"]
        # We generate a unique request ID client-side for each request
        headers["X-Request-Id"] = _generate_request_id()
        headers["User-Agent"] = self.api_client.default_headers["User-Agent"]
        headers["Accept"] = "application/json"
        return headers

    def make_generic_api_request(  # noqa: PLR0913 # pylint: disable=too-many-arguments
        self,
        *,
        endpoint: str,
        method: str,
        headers: Union[dict, None] = None,
        body: Union[dict, None] = None,
        files=None,
    ) -> HTTPResponse:
        """
        Make a generic API request to the specified endpoint, utilizing many of the provided tools
        from the generated api client

        :param endpoint: the endpoint to send the request to - the url path appended after the
            endpoint including a / at the beginging
        :param method: the HTTP method to use
        :param body: the request body

        :return: a dictionary containing the response
        """
        # HEADERS MUST BE THE 4TH ARGUMENT, 0 INDEXED
        if not headers:
            headers = self.get_raw_headers()
        return self.api_client.call_api(
            endpoint,
            method,
            None,  # Path Params
            None,  # Query params
            headers,  # header params
            body=body,  # body
            files=files,  # files
            auth_settings=["ApiToken"],
            _preload_content=False,  # This returns the urllib3 response rather than trying any type of processing
        )

    def edge_base_url(self) -> str:
        """Return the scheme+host+port of the configured endpoint, without the /device-api path."""
        parsed = urlparse(self.configuration.host)
        return urlunparse((parsed.scheme, parsed.netloc, "", "", "", ""))

    # ---------------------------------------------------------------------------
    # ML Pipeline methods
    # ---------------------------------------------------------------------------

    def list_detector_pipelines(
        self, detector: Union[str, Detector], page: int = 1, page_size: int = 10
    ) -> PaginatedMLPipelineList:
        """
        Lists all ML pipelines associated with a given detector.

        Each detector can have multiple pipelines (active, edge, shadow, etc.). This method returns
        all of them, which is useful when selecting a source pipeline to seed a new PrimingGroup.

        **Example usage**::

            gl = ExperimentalApi()
            detector = gl.get_detector("det_abc123")
            pipelines = gl.list_detector_pipelines(detector)
            for p in pipelines.results:
                if p.is_active_pipeline:
                    print(f"Active pipeline: {p.id}, config={p.pipeline_config}")

        :param detector: A Detector object or detector ID string.
        :param page: The page number to retrieve (1-based indexing).
        :param page_size: The number of pipelines to return per page.
        :return: PaginatedMLPipelineList containing the requested page of pipelines and pagination metadata.
        """
        detector_id = detector.id if isinstance(detector, Detector) else detector
        try:
            obj = self.detectors_api.list_detector_pipelines(detector_id, page=page, page_size=page_size)
            return PaginatedMLPipelineList.model_validate(obj.to_dict())
        except NotFoundException as e:
            raise NotFoundError(f"Detector '{detector_id}' not found.") from e

    # ---------------------------------------------------------------------------
    # PrimingGroup methods
    # ---------------------------------------------------------------------------

    def list_priming_groups(self, page: int = 1, page_size: int = 10) -> PaginatedPrimingGroupList:
        """
        Lists all PrimingGroups owned by the authenticated user's account.

        PrimingGroups let you seed new detectors with a pre-trained model so they start with a
        meaningful head start instead of a blank slate.

        **Example usage**::

            gl = ExperimentalApi()
            groups = gl.list_priming_groups()
            for g in groups.results:
                print(f"{g.name}: {g.id}")

        :param page: The page number to retrieve (1-based indexing).
        :param page_size: The number of priming groups to return per page.
        :return: PaginatedPrimingGroupList containing the requested page of priming groups and pagination metadata.
        """
        obj = self.priming_groups_api.list_priming_groups(page=page, page_size=page_size)
        return PaginatedPrimingGroupList.model_validate(obj.to_dict())

    def create_priming_group(  # noqa: PLR0913 # pylint: disable=too-many-arguments
        self,
        name: str,
        source_ml_pipeline_id: str,
        detector_mode: ModeEnum,
        canonical_query: Optional[str] = None,
        disable_shadow_pipelines: bool = False,
    ) -> PrimingGroup:
        """
        Creates a new PrimingGroup seeded from an existing ML pipeline.

        The trained model binary from the source pipeline is copied into the new PrimingGroup.
        Detectors subsequently created with this PrimingGroup's ID will start with that model
        already loaded, bypassing the cold-start period.

        **Example usage**::

            gl = ExperimentalApi()
            detector = gl.get_detector("det_abc123")
            pipelines = gl.list_detector_pipelines(detector)
            active = next(p for p in pipelines.results if p.is_active_pipeline)

            priming_group = gl.create_priming_group(
                name="door-detector-primer",
                source_ml_pipeline_id=active.id,
                detector_mode=ModeEnum.BINARY,
                canonical_query="Is the door open?",
                disable_shadow_pipelines=True,
            )
            print(f"Created priming group: {priming_group.id}")

        :param name: A short, descriptive name for the priming group.
        :param source_ml_pipeline_id: The ID of an MLPipeline whose trained model will seed this group.
                                      The pipeline must belong to a detector in your account.
        :param detector_mode: Detector mode this priming group is intended for (BINARY, MULTI_CLASS, etc.).
                              Must match the mode supported by the source MLPipeline's pipeline_config.
        :param canonical_query: An optional description of the visual question this group answers.
        :param disable_shadow_pipelines: If True, detectors created in this group will not receive
                                         default shadow pipelines, ensuring the primed model stays active.
        :return: The created PrimingGroup object.
        """
        request = PrimingGroupCreationInputRequest(
            name=name,
            source_ml_pipeline_id=source_ml_pipeline_id,
            detector_mode=ModeEnum(detector_mode).value,
            canonical_query=canonical_query,
            disable_shadow_pipelines=disable_shadow_pipelines,
        )
        result = self.priming_groups_api.create_priming_group(request)
        return PrimingGroup.model_validate(result.to_dict())

    def get_priming_group(self, priming_group_id: str) -> PrimingGroup:
        """
        Retrieves a PrimingGroup by ID.

        **Example usage**::

            gl = ExperimentalApi()
            pg = gl.get_priming_group("pg_abc123")
            print(f"Priming group name: {pg.name}")

        :param priming_group_id: The ID of the PrimingGroup to retrieve.
        :return: The PrimingGroup object.
        """
        try:
            result = self.priming_groups_api.get_priming_group(priming_group_id)
            return PrimingGroup.model_validate(result.to_dict())
        except NotFoundException as e:
            raise NotFoundError(f"PrimingGroup '{priming_group_id}' not found.") from e
        except ApiException as e:
            # Handle 410 Gone (soft-deleted priming groups)
            if e.status == HTTPStatus.GONE:
                raise NotFoundError(f"PrimingGroup '{priming_group_id}' has been deleted.") from e
            raise

    def delete_priming_group(self, priming_group_id: str) -> None:
        """
        Deletes (soft-deletes) a PrimingGroup owned by the authenticated user.

        This does not delete any detectors that were created using this priming group —
        it only removes the priming group itself. Detectors already created remain unaffected.

        **Example usage**::

            gl = ExperimentalApi()
            gl.delete_priming_group("pg_abc123")

        :param priming_group_id: The ID of the PrimingGroup to delete.
        """
        try:
            self.priming_groups_api.delete_priming_group(priming_group_id)
        except NotFoundException as e:
            raise NotFoundError(f"PrimingGroup '{priming_group_id}' not found.") from e

    def create_alert(  # noqa: PLR0913 # pylint: disable=too-many-arguments
        self,
        alert_id: Union[str, UUID],
        triggered_at: datetime,
        image_query_count: int,
        lens_id: str,
        camera_id: str,
        device_id: str,
    ) -> Alert:
        """
        Creates an alert raised by your system, identified by your own UUID.

        Creating the same alert again with the same fields returns the existing alert, so retries
        are safe. Creating it again with different fields raises an ``ApiException`` with status 409.

        **Example usage**::

            gl = ExperimentalApi()
            alert = gl.create_alert(
                alert_id="0b6f1d2e-4c1a-4f1e-9a43-6a3f9c2d8e71",
                triggered_at=datetime(2026, 11, 16, 14, 3, 12, tzinfo=timezone.utc),
                image_query_count=2,
                lens_id="person_down_lens",
                camera_id="cam-north-entrance",
                device_id="4a1f3c90b27e",
            )

        :param alert_id: Your own unique ID (a UUID) for the alert. Later calls refer to it by this ID.
        :param triggered_at: When your system raised the alert. Must be timezone-aware.
        :param image_query_count: How many image queries you will attach to this alert (1 to 100).
        :param lens_id: The lens that raised the alert.
        :param camera_id: The camera the alert came from.
        :param device_id: The device the alert came from.
        :return: The created (or already existing) Alert.
        :raises ValueError: If ``alert_id`` is not a UUID or ``triggered_at`` has no timezone.
        """
        request = AlertCreationInputRequest(
            id=str(UUID(str(alert_id))),
            triggered_at=_require_timezone("triggered_at", triggered_at),
            image_query_count=image_query_count,
            lens_id=lens_id,
            camera_id=camera_id,
            device_id=device_id,
        )
        result = self.alerts_api.create_alert(request)
        return Alert.model_validate(result.to_dict())

    def add_alert_verdict(  # noqa: PLR0913 # pylint: disable=too-many-arguments
        self,
        alert: Union[Alert, str, UUID],
        source: Union[AlertVerdictSourceEnum, str],
        verdict: Union[AlertVerdictEnum, str],
        decided_at: datetime,
        rationale: Optional[str] = None,
        reviewer: Optional[str] = None,
    ) -> Verdict:
        """
        Adds a VLM verdict to an alert. An alert keeps every verdict it gets, so retrying a call that
        may have succeeded adds a duplicate verdict.

        The verdict may be added before the alert itself is created; it is kept, and the alert is
        filled in when ``create_alert`` is called with the same ID.

        **Example usage**::

            gl = ExperimentalApi()
            verdict = gl.add_alert_verdict(
                alert="0b6f1d2e-4c1a-4f1e-9a43-6a3f9c2d8e71",
                source=AlertVerdictSourceEnum.VLM,
                verdict=AlertVerdictEnum.FALSE_ALARM,
                decided_at=datetime(2026, 11, 16, 14, 3, 15, tzinfo=timezone.utc),
                rationale="The person is kneeling to tie a shoe.",
                reviewer="gpt-5.4",
            )

        :param alert: The Alert, or your UUID for it.
        :param source: Who decided. Only ``AlertVerdictSourceEnum.VLM`` is accepted for now; the server
                       returns 400 for ``HUMAN``.
        :param verdict: The decision: ``AlertVerdictEnum.FALSE_ALARM``, ``CONFIRMED`` or ``UNSURE``.
        :param decided_at: When the VLM or operator made the decision. Must be timezone-aware.
        :param rationale: Optional explanation of the decision.
        :param reviewer: Optional free-form reviewer, such as a model name or an operator ID.
        :return: The created Verdict.
        :raises ValueError: If the alert ID is not a UUID, ``source`` or ``verdict`` is not a valid
                            value, or ``decided_at`` has no timezone.
        """
        alert_id = alert.id if isinstance(alert, Alert) else UUID(str(alert))
        kwargs = {}
        if rationale is not None:
            kwargs["rationale"] = rationale
        if reviewer is not None:
            kwargs["reviewer"] = reviewer
        request = VerdictCreationInputRequest(
            source=AlertVerdictSourceEnum(source).value,
            verdict=OpenApiAlertVerdictEnum(AlertVerdictEnum(verdict).value),
            decided_at=_require_timezone("decided_at", decided_at),
            **kwargs,
        )
        result = self.alerts_api.create_alert_verdict(str(alert_id), request)
        return Verdict.model_validate(result.to_dict())

    def submit_alert_image_query(
        self,
        alert: Union[Alert, str, UUID],
        edge_image_query: ImageQuery,
        index: int,
        image: Union[str, bytes, Image.Image, BytesIO, BufferedReader, np.ndarray],
    ) -> ImageQuery:
        """
        Attaches one image of an alert as a cloud image query, and records the edge model's answer on it.

        The image query goes on the detector of ``edge_image_query`` and is always sent for human review.
        The edge model's answer (label or count, confidence, ROIs and model binary ID) is taken from
        ``edge_image_query`` and recorded as an edge label, which is never used for training.

        ``image`` must be exactly the image the Edge Endpoint answered for ``edge_image_query``: the same
        frame or crop, not an annotated copy and not a later frame. Otherwise the human label and the edge
        label describe different pictures.

        Calling this again with the same alert and index returns the image query already attached there
        without adding a second edge label, so retries are safe.

        **Example usage**::

            gl = ExperimentalApi(endpoint="http://localhost:30101")  # an Edge Endpoint
            edge_iq = gl.ask_ml(detector_id, frame)
            ...
            gl.create_alert(alert_id, triggered_at=..., image_query_count=1, lens_id=..., camera_id=..., device_id=...)
            cloud_iq = gl.submit_alert_image_query(alert_id, edge_iq, index=0, image=frame)

        :param alert: The Alert, or your UUID for it. The alert must already be created with ``create_alert``.
        :param edge_image_query: The image query an Edge Endpoint returned for ``image``. It must have been
                                 answered by the edge model (``result.from_edge``). Its
                                 ``result.model_binary_id`` is recorded as is, and is None when the edge model
                                 has no trained binary yet.
        :param index: The image's position in the alert, from 0 to the alert's ``image_query_count`` - 1.
        :param image: The image, in the same formats ``submit_image_query`` accepts.
        :return: The cloud ImageQuery attached to the alert.
        :raises ValueError: If the alert ID is not a UUID, or ``edge_image_query`` has no edge answer to record.
        :raises ApiException: With status 404 if the alert has not been created, 400 if ``index`` is out of
                              range, or 409 if ``index`` is already attached on a different detector.
        """
        alert_id = alert.id if isinstance(alert, Alert) else UUID(str(alert))
        edge_label = _edge_label_kwargs(edge_image_query)

        image_bytesio: ByteStreamWrapper = parse_supported_image_types(image)
        if self.shrink_oversized_images:
            image_bytesio = ByteStreamWrapper(data=shrink_image_if_needed(image_bytesio.read()))

        result = self.alerts_api.submit_alert_image_query(
            str(alert_id), edge_image_query.detector_id, index, body=image_bytesio
        )
        image_query = ImageQuery.model_validate(result.to_dict())

        try:
            self.add_edge_label(image_query, **edge_label)
        except ApiException as e:
            # A retry after the edge label landed; the image query already has it.
            if e.status != HTTPStatus.CONFLICT:
                raise
        return image_query


def _edge_label_kwargs(edge_image_query: ImageQuery) -> Dict[str, Any]:
    """Return the ``add_edge_label`` arguments for the edge model's answer on ``edge_image_query``.

    Raises ValueError if it has no result, wasn't answered by an edge model, or lacks a confidence or count.
    """
    result = edge_image_query.result
    if result is None:
        raise ValueError(f"Edge image query {edge_image_query.id} has no result.")
    if not result.from_edge:
        raise ValueError(
            f"Edge image query {edge_image_query.id} was not answered by an edge model (result.from_edge is not "
            "true). Pass the image query an Edge Endpoint returned from its own model."
        )
    if result.confidence is None:
        raise ValueError(f"Edge image query {edge_image_query.id} has no result.confidence.")

    # Edge Endpoints leave result.result_type unset, so binary, multiclass and bounding box results all parse as
    # BinaryClassificationResult. The top-level result_type is always set, so branch on it instead of the class.
    result_type = edge_image_query.result_type
    if result_type == ResultTypeEnum.counting:
        if result.count is None:
            raise ValueError(f"Edge image query {edge_image_query.id} has no result.count.")
        label, rois = result.count, edge_image_query.rois or []
    elif result_type == ResultTypeEnum.bounding_box:
        label, rois = result.label, edge_image_query.rois or []
    elif result_type in (ResultTypeEnum.binary_classification, ResultTypeEnum.multi_classification):
        label, rois = result.label, None
    else:
        raise ValueError(f"Edge labels are not supported for {result_type.value} results.")
    return {"label": label, "confidence": result.confidence, "model_binary_id": result.model_binary_id, "rois": rois}


def _require_timezone(name: str, value: datetime) -> datetime:
    """Return ``value`` unchanged, raising ValueError if it is a naive datetime."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware, e.g. datetime.now(timezone.utc).")
    return value
