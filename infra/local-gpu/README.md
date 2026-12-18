# Local GPU inference manifests

`compose.yaml` is a deployment contract for a UAE-local GPU inference node.
It is intentionally not provisioned by this repository: hardware, node
procurement, residency/DPA updates and credential injection remain external
gates E1/E5/E9. Runtime status in `GET /api/enterprise/v1/local-inference/status`
stays `not-provisioned` until an operator deploys and verifies a real node.
