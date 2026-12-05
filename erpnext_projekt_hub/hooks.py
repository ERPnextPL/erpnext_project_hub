import frappe

app_name = "erpnext_projekt_hub"
app_title = "Projekt HUB"
app_publisher = "Krzysztof"
app_description = "New Project design in ERPnext"
app_email = "krzysztof@erpetch.pl"
app_license = "mit"

export_python_type_annotations = True

# Apps
# ------------------

required_apps = ["erpnext"]

# Each item in the list will be shown as an app in the apps page
add_to_apps_screen = [
	{
		"name": "erpnext_projekt_hub",
		"logo": "/assets/erpnext_projekt_hub/frontend/favicon.svg",
		"title": "Projekt HUB",
		"route": "/project-hub",
		"has_permission": "erpnext_projekt_hub.access.has_project_hub_access",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
app_include_css = [
	"/assets/erpnext_projekt_hub/css/kanban_custom.css",
	"/assets/erpnext_projekt_hub/css/erpnext_projekt_hub.css",
]
app_include_js = "/assets/erpnext_projekt_hub/js/kanban_custom.js"

# include js, css files in header of web template
web_include_css = "/assets/erpnext_projekt_hub/css/erpnext_projekt_hub.css"
# web_include_js = "/assets/erpnext_projekt_hub/js/erpnext_projekt_hub.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "erpnext_projekt_hub/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
doctype_js = {
	"Project": "public/js/project.js",
	"Timesheet": ["public/js/timesheet_timer_override.js", "public/js/timesheet_approval.js"],
	"Task": "public/js/task_completion.js",
	"Customer Request": ["public/js/request_queue.js", "public/js/customer_request.js"],
	"Change Request": ["public/js/request_queue.js", "public/js/change_request.js"],
}
doctype_list_js = {"Timesheet": "public/js/timesheet_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Website route rules for SPA
website_route_rules = [
	{"from_route": "/project-hub/<path:app_path>", "to_route": "project-hub"},
]

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "erpnext_projekt_hub/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "erpnext_projekt_hub.utils.jinja_methods",
# 	"filters": "erpnext_projekt_hub.utils.jinja_filters"
# }

# Installation
# ------------

before_install = "erpnext_projekt_hub.install.before_install"
after_install = "erpnext_projekt_hub.install.after_install"
# Uninstallation
# ------------

# before_uninstall = "erpnext_projekt_hub.uninstall.before_uninstall"
after_uninstall = "erpnext_projekt_hub.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "erpnext_projekt_hub.utils.before_app_install"
# after_app_install = "erpnext_projekt_hub.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "erpnext_projekt_hub.utils.before_app_uninstall"
# after_app_uninstall = "erpnext_projekt_hub.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "erpnext_projekt_hub.notifications.get_notification_config"

# Permissions
# -----------
# Permissions evaluated in scripted ways

permission_query_conditions = {
	"Work Plan Entry": "erpnext_projekt_hub.projekt_hub.doctype.work_plan_entry.work_plan_entry.get_permission_query_conditions",
}

has_permission = {
	"Work Plan Entry": "erpnext_projekt_hub.projekt_hub.doctype.work_plan_entry.work_plan_entry.has_permission",
}

# DocType Class
# ---------------
# Override standard doctype classes

# HubTask keeps a missed due date from overwriting the task status, and
# HubTimesheet stops time log approval from rewriting it. Frappe v16
# can mix it into ERPNext's controller; v15 has no extend_doctype_class hook, so
# there the class has to be replaced.
if int(frappe.__version__.split(".")[0]) >= 16:
	extend_doctype_class = {
		"Task": ["erpnext_projekt_hub.overrides.task.HubTask"],
		"Timesheet": ["erpnext_projekt_hub.overrides.timesheet.HubTimesheet"],
	}
else:
	# nosemgrep: frappe-semgrep-rules.rules.override-doctype-class
	override_doctype_class = {
		"Task": "erpnext_projekt_hub.overrides.task.HubTask",
		"Timesheet": "erpnext_projekt_hub.overrides.timesheet.HubTimesheet",
	}

# Document Events
# ---------------
# Hook on document methods and events

doc_events = {
	"Task": {
		"validate": "erpnext_projekt_hub.overrides.task.set_overdue_flag",
		"on_update": "erpnext_projekt_hub.events.task_events.on_task_update",
		"on_trash": "erpnext_projekt_hub.events.task_events.on_task_trash",
	},
	"Notification Log": {
		"before_insert": "erpnext_projekt_hub.events.notification_log_events.before_insert",
	},
	# Approval workflow: edit lock while waiting, submit/cancel only through it, notifications.
	"Timesheet": {
		"onload": "erpnext_projekt_hub.timesheet_approval.onload",
		"validate": "erpnext_projekt_hub.timesheet_approval.validate",
		"before_submit": "erpnext_projekt_hub.timesheet_approval.before_submit",
		"before_cancel": "erpnext_projekt_hub.timesheet_approval.before_cancel",
		"on_change": "erpnext_projekt_hub.timesheet_approval.on_change",
	},
	"ToDo": {
		"before_insert": [
			"erpnext_projekt_hub.events.todo_events.set_task_assignment_description",
			"erpnext_projekt_hub.events.todo_events.set_task_assignment_date",
		],
	},
}

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"erpnext_projekt_hub.tasks.all"
# 	],
# 	"daily": [
# 		"erpnext_projekt_hub.tasks.daily"
# 	],
# 	"hourly": [
# 		"erpnext_projekt_hub.tasks.hourly"
# 	],
# 	"weekly": [
# 		"erpnext_projekt_hub.tasks.weekly"
# 	],
# 	"monthly": [
# 		"erpnext_projekt_hub.tasks.monthly"
# 	],
# }

# Testing
# -------

before_tests = "erpnext_projekt_hub.install.before_tests"

# Overriding Methods
# ------------------------------
#
override_whitelisted_methods = {
	# The desk's Actions menu: no Approve / Reject on timesheets the user may not decide on.
	"frappe.model.workflow.get_transitions": "erpnext_projekt_hub.timesheet_approval.get_workflow_transitions",
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "erpnext_projekt_hub.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["erpnext_projekt_hub.utils.before_request"]
# after_request = ["erpnext_projekt_hub.utils.after_request"]

# Job Events
# ----------
# before_job = ["erpnext_projekt_hub.utils.before_job"]
# after_job = ["erpnext_projekt_hub.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"erpnext_projekt_hub.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

# Fixtures
# --------
fixtures = [
	{
		"dt": "Custom Field",
		"filters": [
			[
				"name",
				"in",
				[
					"Task-milestone",
					"Task-reference_link",
					"Task-hub_is_overdue",
					"Task-is_blocked",
				],
			]
		],
	},
	{
		"dt": "Workspace Link",
		"filters": [["parent", "=", "Projects"], ["label", "=", "Project Milestone"]],
	},
	{
		"dt": "Workspace Shortcut",
		"filters": [["parent", "=", "Projects"], ["link_to", "=", "Project Milestone"]],
	},
	{
		"dt": "Workspace Shortcut",
		"filters": [["parent", "=", "Projects"], ["type", "=", "URL"], ["url", "=", "/project-hub"]],
	},
]
