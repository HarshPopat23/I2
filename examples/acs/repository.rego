package i2_repository

import rego.v1

default verdict := {"decision": "deny", "reason": "outside_repository_policy"}

verdict := {"decision": "allow"} if {
    input.policy_target.value.owner == "example"
    input.policy_target.value.repo == "demo"
    input.policy_target.value.branch == "feature"
    input.policy_target.value.path == "cache.tmp"
}
