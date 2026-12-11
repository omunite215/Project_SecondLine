package system.authz_test

import rego.v1

import data.system.authz

test_decision_query_allowed if authz.allow with input as {"method": "POST", "path": ["v1", "data", "secondline", "decision"]}

test_health_allowed if authz.allow with input as {"method": "GET", "path": ["health"]}

test_policy_write_denied if not authz.allow with input as {"method": "PUT", "path": ["v1", "policies", "x"]}

test_policy_delete_denied if not authz.allow with input as {"method": "DELETE", "path": ["v1", "policies", "secondline"]}

test_data_write_denied if not authz.allow with input as {"method": "PUT", "path": ["v1", "data", "secondline", "thresholds"]}

test_data_patch_denied if not authz.allow with input as {"method": "PATCH", "path": ["v1", "data"]}

test_other_queries_denied if not authz.allow with input as {"method": "POST", "path": ["v1", "data", "secondline"]}

test_whole_data_read_denied if not authz.allow with input as {"method": "GET", "path": ["v1", "data"]}

test_ad_hoc_query_denied if not authz.allow with input as {"method": "POST", "path": ["v1", "query"]}

test_config_and_status_denied if {
	not authz.allow with input as {"method": "GET", "path": ["v1", "config"]}
	not authz.allow with input as {"method": "GET", "path": ["v1", "status"]}
}

test_empty_input_denied if not authz.allow with input as {}
