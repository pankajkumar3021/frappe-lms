app_name = "gradex_agent"
app_title = "Gradex Agent"
app_publisher = "Gradex"
app_description = "Disha, the Gradex assistant"
app_email = "dev@example.com"
app_license = "mit"

required_apps = ["raven", "lms"]
after_install = "gradex_agent.install.after_install"
after_migrate = "gradex_agent.install.make_agent_user"

auth_hooks = ["gradex_agent.gate.check"]
doc_events = {"Raven Message": {"after_insert": "gradex_agent.inbound.on_message"}}

use_json_request_body = True
export_python_type_annotations = True
require_type_annotated_api_methods = True

# Cron times are in the site time zone (Asia/Kolkata).
scheduler_events = {
	"cron": {
		"0 9 * * *": ["gradex_agent.standup.run"],
		"0 18 * * 0": ["gradex_agent.checkin.run"],
		"0 8 * * 1": ["gradex_agent.inbound.request_weekly_summary"],
		"30 8 * * 1": ["gradex_agent.feedback.fallback_report"],
	}
}
