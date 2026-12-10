# OM-10 OM-01-review I5 SEC-04: OPA's own API authorization (`opa run --authorization=basic`). The only things any
# caller may do are ask for the secondline decision and check health. Policy and data writes (PUT /v1/policies,
# PUT/PATCH /v1/data), other queries, config and status are denied, so a container on OPA's network can't swap the
# policy or read what it isn't meant to.
package system.authz

import rego.v1

default allow := false

allow if {
	input.method == "POST"
	input.path == ["v1", "data", "secondline", "decision"]
}

allow if {
	input.method == "GET"
	input.path == ["health"]
}
