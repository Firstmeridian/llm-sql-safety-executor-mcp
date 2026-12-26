Execute a registered Query Skill on the selected connection.
If the exact skill_name is unknown, call list_skills on that connection
first. Use detail_level="full" to get its parameters in the same call.
If only the parameters are unknown, use get_skill_detail.

Args:
    skill_name: Exact name of the executable Skill
    params: Object matching its declared schema, bound as named SQL parameters

Returns:
    Query results (same format as query(), plus skill_name). Each template
    is checked under the target's read policy. SQL/policy failures return
    success=false, error_code, a safe error and an optional hint.
