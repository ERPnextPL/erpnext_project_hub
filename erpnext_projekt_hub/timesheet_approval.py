"""Approval of Timesheets: an employee sends hours, an approver approves or rejects them.

The approval stage lives in ``workflow_state`` (workflow "Timesheet Approval"):

	Draft --Send for Approval--> Pending Approval --Approve--> Approved --Cancel--> Cancelled
	  ^                               |   |  ^
	  +-------- Withdraw -------------+ Reject  Resubmit
	            (author only)             v  |
	                                    Rejected

Approvers never approve or reject their own hours; System Manager (and Administrator)
have full rights, their own hours included. Timesheet Managers decide on anybody else's
hours, Projects Managers and Project Managers only when they are asked to (get_approvers).
Whoever may not decide on hours waiting for approval may not change them either.

The standard ``status`` field keeps tracking billing (Submitted, Billed, Payslip, ...).
Approving submits the timesheet, so only approved hours reach costs, invoices and payroll.

Frappe enforces the workflow's "allow edit" roles in the browser only, and lets anyone with
the Submit permission submit around the workflow. The document hooks below close both gaps
on the server: a timesheet waiting for approval stays locked for its author, and it is
submitted or cancelled only through the workflow.
"""

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import (
	cint,
	cstr,
	escape_html,
	format_date,
	format_datetime,
	get_url,
	get_url_to_form,
	now_datetime,
)

DOCTYPE = "Timesheet"
WORKFLOW_NAME = "Timesheet Approval"
STATE_FIELD = "workflow_state"

DRAFT = "Draft"
PENDING = "Pending Approval"
APPROVED = "Approved"
REJECTED = "Rejected"
CANCELLED = "Cancelled"

SEND_FOR_APPROVAL = "Send for Approval"
APPROVE = "Approve"
REJECT = "Reject"
RESUBMIT = "Resubmit"
WITHDRAW = "Withdraw"
CANCEL = "Cancel"

TIMESHEET_MANAGER = "Timesheet Manager"
PROJECT_MANAGER = "Project Manager"  # kierownik projektu, see setup_customer_change_requests
# Approve and reject the hours of others, never their own.
APPROVER_ROLES = (TIMESHEET_MANAGER, "Projects Manager", PROJECT_MANAGER)
# Full rights: see everything, approve (their own hours too), reject and cancel.
# Administrator has every role, so it counts as one of these.
ADMIN_ROLES = ("System Manager",)
REVIEWER_ROLES = (*APPROVER_ROLES, *ADMIN_ROLES)
CANCEL_ROLES = (TIMESHEET_MANAGER, *ADMIN_ROLES)
# Roles that log their own hours. "Employee Self Service" comes with HRMS and "Timesheet
# User" with apps like Project Control; either may be missing.
EMPLOYEE_ROLES = ("Employee", "Employee Self Service", "Projects User", "Timesheet User")
# Submitting is the approval itself, so these roles lose Submit on Timesheet.
ROLES_WITHOUT_SUBMIT = ("Employee Self Service", "Projects User", "HR User")

FULL_RIGHTS = (
	"read",
	"write",
	"create",
	"delete",
	"submit",
	"cancel",
	"amend",
	"report",
	"export",
	"print",
	"email",
	"share",
)
APPROVER_RIGHTS = ("read", "write", "create", "submit", "report", "export", "print", "email", "share")
APPROVER_PERMISSIONS = {
	TIMESHEET_MANAGER: FULL_RIGHTS,
	"Projects Manager": APPROVER_RIGHTS,
	PROJECT_MANAGER: APPROVER_RIGHTS,
	# Standard ERPNext gives System Manager no access to timesheets at all.
	"System Manager": FULL_RIGHTS,
}
# Saving a timesheet recalculates its tasks and projects, so ERPNext requires the person
# approving or rejecting it to be allowed to pick them; approvers also need to open them.
# Standard ERPNext gives Projects Manager and System Manager no Task access.
RELATED_READ_ACCESS = {
	"Task": REVIEWER_ROLES,
	"Project": REVIEWER_ROLES,
}

# Workflow transition condition: only the person whose hours they are may withdraw them.
# ERPNext keeps Timesheet.user set to the employee's user (else the creator).
AUTHOR_CONDITION = "frappe.session.user == (doc.user or doc.owner)"

# Workflow State records are shared by every workflow. These three colours are part of the
# process (list and form indicators), the others are only created when missing.
STATE_STYLES = {PENDING: "Warning", APPROVED: "Success", REJECTED: "Danger"}
DEFAULT_STATE_STYLES = {DRAFT: "", CANCELLED: "Inverse"}

# Approver queue on the Projects workspace. Filters use the 4-item form, see
# setup_customer_change_requests.ANALYSIS_QUEUE_FILTERS.
TO_APPROVE_FILTERS = [[DOCTYPE, STATE_FIELD, "=", PENDING]]
TO_APPROVE_SHORTCUT = ("Timesheets to Approve", DOCTYPE, "Orange", TO_APPROVE_FILTERS, "{} to approve")

CUSTOM_FIELDS = {
	DOCTYPE: [
		{
			"fieldname": "approval_section",
			"fieldtype": "Section Break",
			"label": "Approval",
			"insert_after": "end_date",
		},
		{
			"fieldname": STATE_FIELD,
			"fieldtype": "Link",
			"options": "Workflow State",
			"label": "Approval Status",
			"insert_after": "approval_section",
			"read_only": 1,
			"allow_on_submit": 1,
			"no_copy": 1,
			"in_standard_filter": 1,
		},
		{
			"fieldname": "approval_requested_on",
			"fieldtype": "Datetime",
			"label": "Sent for Approval On",
			"insert_after": STATE_FIELD,
			"read_only": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "approval_column_break",
			"fieldtype": "Column Break",
			"insert_after": "approval_requested_on",
		},
		{
			"fieldname": "reviewed_by",
			"fieldtype": "Link",
			"options": "User",
			"label": "Reviewed By",
			"insert_after": "approval_column_break",
			"read_only": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "reviewed_on",
			"fieldtype": "Datetime",
			"label": "Reviewed On",
			"insert_after": "reviewed_by",
			"read_only": 1,
			"no_copy": 1,
		},
		{
			"fieldname": "rejection_reason",
			"fieldtype": "Small Text",
			"label": "Rejection Reason",
			"description": "Required when rejecting. The employee sees it and corrects the hours.",
			"insert_after": "reviewed_on",
			"read_only": 1,
			"no_copy": 1,
			"depends_on": "eval:doc.rejection_reason",
		},
	]
}


# Setup
# -----


def setup():
	"""Create (or re-sync) everything the approval process needs. Safe to run repeatedly."""
	ensure_roles()
	ensure_workflow_states_and_actions()
	create_custom_fields(CUSTOM_FIELDS, update=True)
	ensure_workflow()
	ensure_permissions()
	backfill_workflow_state()
	ensure_workspace_shortcut()


def ensure_roles():
	for role in (TIMESHEET_MANAGER, PROJECT_MANAGER):
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
				ignore_permissions=True
			)


def ensure_workflow_states_and_actions():
	for state, style in {**DEFAULT_STATE_STYLES, **STATE_STYLES}.items():
		if not frappe.db.exists("Workflow State", state):
			frappe.get_doc(
				{"doctype": "Workflow State", "workflow_state_name": state, "style": style}
			).insert(ignore_permissions=True)
		elif state in STATE_STYLES and frappe.db.get_value("Workflow State", state, "style") != style:
			frappe.db.set_value("Workflow State", state, "style", style)

	for action in (SEND_FOR_APPROVAL, APPROVE, REJECT, RESUBMIT, WITHDRAW, CANCEL):
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action}).insert(
				ignore_permissions=True
			)


def ensure_workflow():
	employee_roles = _existing_roles(EMPLOYEE_ROLES)
	approver_roles = _existing_roles(APPROVER_ROLES)
	admin_roles = _existing_roles(ADMIN_ROLES)
	cancel_roles = _existing_roles(CANCEL_ROLES)
	reviewers = _unique(approver_roles + admin_roles)
	authors = _unique(employee_roles + reviewers)

	# One row per role that may edit the document in that state. Workflow Actions (the
	# approvers' inbox) are created only for transitions into a non-optional state, so
	# only Approve creates them: drafts and withdrawals do not reach every employee.
	states = [
		(DRAFT, "0", authors, {"is_optional_state": 1}),
		(PENDING, "0", reviewers, {"is_optional_state": 1}),
		(REJECTED, "0", authors, {"is_optional_state": 1}),
		# The list and form show the billing status (Billed, Payslip, ...) of approved timesheets.
		(APPROVED, "1", cancel_roles, {"avoid_status_override": 1}),
		(CANCELLED, "2", cancel_roles, {"is_optional_state": 1}),
	]
	no_self_approval = {"allow_self_approval": 0}
	author_only = {"condition": AUTHOR_CONDITION}
	# Frappe applies the last row matching the user's roles, so the admin rows come last:
	# a System Manager who is also an approver may approve their own hours.
	transitions = [
		(DRAFT, SEND_FOR_APPROVAL, PENDING, authors, {}),
		(PENDING, APPROVE, APPROVED, approver_roles, no_self_approval),
		(PENDING, APPROVE, APPROVED, admin_roles, {}),
		(PENDING, REJECT, REJECTED, approver_roles, no_self_approval),
		(PENDING, REJECT, REJECTED, admin_roles, {}),
		(PENDING, WITHDRAW, DRAFT, authors, author_only),
		(REJECTED, RESUBMIT, PENDING, authors, {}),
		(APPROVED, CANCEL, CANCELLED, cancel_roles, {}),
	]

	if frappe.db.exists("Workflow", WORKFLOW_NAME):
		workflow = frappe.get_doc("Workflow", WORKFLOW_NAME)
	else:
		workflow = frappe.new_doc("Workflow")
		workflow.workflow_name = WORKFLOW_NAME

	workflow.document_type = DOCTYPE
	workflow.workflow_state_field = STATE_FIELD
	workflow.is_active = 1
	workflow.override_status = 0
	# The Hub sends its own e-mails (see notify); Frappe's would offer Reject without a reason.
	workflow.send_email_alert = 0
	workflow.set(
		"states",
		[
			{"state": state, "doc_status": doc_status, "allow_edit": role, **extra}
			for state, doc_status, roles, extra in states
			for role in roles
		],
	)
	workflow.set(
		"transitions",
		[
			{
				"state": state,
				"action": action,
				"next_state": next_state,
				"allowed": role,
				"allow_self_approval": 1,
				"condition": None,
				**extra,
			}
			for state, action, next_state, roles, extra in transitions
			for role in roles
		],
	)
	workflow.save(ignore_permissions=True)


def ensure_permissions():
	"""Submit comes only from the Approve transition; approvers get the rights they need for it."""
	from frappe.permissions import setup_custom_perms

	setup_custom_perms(DOCTYPE)

	for name in frappe.get_all(
		"Custom DocPerm",
		filters={"parent": DOCTYPE, "role": ["in", ROLES_WITHOUT_SUBMIT], "submit": 1},
		pluck="name",
	):
		frappe.db.set_value("Custom DocPerm", name, "submit", 0)

	for role, rights in APPROVER_PERMISSIONS.items():
		_grant(DOCTYPE, role, rights)

	for doctype, roles in RELATED_READ_ACCESS.items():
		for role in roles:
			_grant(doctype, role, ("read", "select"))

	for doctype in (DOCTYPE, *RELATED_READ_ACCESS):
		frappe.clear_cache(doctype=doctype)


def _grant(doctype, role, rights):
	"""Add rights to the role's level-0 rule of the doctype, keeping the rights it has."""
	from frappe.permissions import setup_custom_perms

	if not frappe.db.exists("Role", role):
		return
	setup_custom_perms(doctype)

	name = frappe.db.get_value(
		"Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0, "if_owner": 0}
	)
	if name:
		perm = frappe.get_doc("Custom DocPerm", name)
		if all(perm.get(right) for right in rights):
			return
	else:
		perm = frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": doctype,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": 0,
			}
		)
	for right in rights:
		perm.set(right, 1)
	perm.save(ignore_permissions=True)


def backfill_workflow_state():
	"""Existing timesheets: Draft stays Draft, submitted ones count as Approved, cancelled as Cancelled."""
	Timesheet = frappe.qb.DocType(DOCTYPE)
	state_field = Timesheet[STATE_FIELD]
	for docstatus, state in ((0, DRAFT), (1, APPROVED), (2, CANCELLED)):
		(
			frappe.qb.update(Timesheet)
			.set(state_field, state)
			.where(Timesheet.docstatus == docstatus)
			.where(state_field.isnull() | (state_field == ""))
		).run()


def ensure_workspace_shortcut():
	from erpnext_projekt_hub.patches.post_model_sync.setup_customer_change_requests import (
		WORKSPACE_NAME,
		ensure_shortcut_in_content,
		ensure_workspace_filtered_shortcut,
	)

	if not frappe.db.exists("Workspace", WORKSPACE_NAME):
		return

	workspace = frappe.get_doc("Workspace", WORKSPACE_NAME)
	changed = ensure_workspace_filtered_shortcut(workspace, *TO_APPROVE_SHORTCUT)
	content, content_changed = ensure_shortcut_in_content(workspace.content, TO_APPROVE_SHORTCUT[0])
	if content_changed:
		workspace.content = content
		changed = True

	if changed:
		workspace.flags.ignore_links = True
		workspace.save(ignore_permissions=True)


# Document hooks
# --------------


def is_enabled() -> bool:
	"""True while the Hub's approval workflow is the active workflow for Timesheet."""
	from frappe.model.workflow import get_workflow_name

	return get_workflow_name(DOCTYPE) == WORKFLOW_NAME


def validate(doc, method=None):
	if not is_enabled() or doc.flags.ignore_timesheet_approval:
		return

	before = doc.get_doc_before_save()
	old_state = before.get(STATE_FIELD) if before else None
	new_state = doc.get(STATE_FIELD)

	# Rights are those over the hours as they were sent: changing the project or the
	# employee in the same save must not hand them to the user.
	sent = before or doc

	if old_state == new_state:
		if new_state == PENDING and not may_decide(sent):
			if is_own_timesheet(sent):
				message = _(
					"This timesheet is waiting for approval, so its hours cannot be changed. "
					"To correct them, withdraw it from approval (Actions → Withdraw) and send it again."
				)
			else:
				message = _(
					"This timesheet is waiting for approval. Only its approver can change these hours."
				)
			frappe.throw(message, title=_("Waiting for approval"))
		return

	if new_state == DRAFT and old_state == PENDING:
		# withdrawn by its author before anyone reviewed it
		doc.approval_requested_on = None
	elif new_state == PENDING:
		doc.approval_requested_on = now_datetime()
		# The decision on the previous version no longer applies; the timeline keeps it.
		doc.reviewed_by = None
		doc.reviewed_on = None
		doc.rejection_reason = None
	elif new_state in (APPROVED, REJECTED):
		# Frappe stops the creator (allow_self_approval); this also covers hours that
		# someone else entered for the approver's own Employee record.
		if not can_review_timesheet(sent):
			frappe.throw(
				_(
					"Only the assigned project manager or an authorized timesheet reviewer can decide on these hours."
				),
				frappe.PermissionError,
				title=_("Not allowed"),
			)
		if (is_own_timesheet(sent) or is_own_timesheet(doc)) and not is_admin():
			frappe.throw(
				_("You cannot approve or reject your own hours. Another approver has to review them."),
				frappe.PermissionError,
				title=_("Not allowed"),
			)
		if new_state == REJECTED and not cstr(doc.rejection_reason).strip():
			frappe.throw(
				_("Please enter the reason for rejection, so the employee knows what to correct."),
				title=_("Rejection reason required"),
			)
		doc.reviewed_by = frappe.session.user
		doc.reviewed_on = now_datetime()


def before_submit(doc, method=None):
	if not is_enabled() or doc.flags.ignore_timesheet_approval:
		return

	# The Approve transition sets the state before submitting; a plain Submit does not.
	if doc.get(STATE_FIELD) != APPROVED:
		frappe.throw(
			_(
				"A timesheet is submitted by approving it. Send it for approval; "
				"a Timesheet Manager, Projects Manager or Project Manager then approves it."
			),
			title=_("Approval required"),
		)


def before_cancel(doc, method=None):
	if not is_enabled() or doc.flags.ignore_timesheet_approval:
		return

	if not _has_any_role(CANCEL_ROLES):
		frappe.throw(
			_("Only a Timesheet Manager or System Manager can cancel an approved timesheet."),
			frappe.PermissionError,
			title=_("Not allowed"),
		)
	# Frappe skips workflow validation on cancel, so a plain Cancel would keep "Approved".
	doc.set(STATE_FIELD, CANCELLED)


def on_change(doc, method=None):
	if not is_enabled() or doc.flags.ignore_timesheet_approval:
		return

	before = doc.get_doc_before_save()
	if not before or before.get(STATE_FIELD) == doc.get(STATE_FIELD):
		return

	state = doc.get(STATE_FIELD)
	# db_set runs on_change too, so another app calling it during this save (e.g. in
	# on_submit) must not repeat the comment and the notification.
	if doc.flags.announced_approval_state == state:
		return
	doc.flags.announced_approval_state = state

	if state == REJECTED:
		doc.add_comment("Comment", _("Rejection reason: {0}").format(escape_html(doc.rejection_reason)))

	if state in (PENDING, APPROVED, REJECTED, CANCELLED):
		notify(doc, state)


def may_decide(doc, user: str | None = None) -> bool:
	"""True when the user may approve, reject or correct hours waiting for approval."""
	return can_review_timesheet(doc, user) and (is_admin(user) or not is_own_timesheet(doc, user))


def onload(doc, method=None):
	# read by public/js/timesheet_approval.js for the message above the form
	if is_enabled() and doc.get(STATE_FIELD) == PENDING:
		doc.set_onload("may_decide_on_hours", may_decide(doc))


@frappe.whitelist()
def get_workflow_transitions(doc: str | dict, raise_exception: bool = False) -> list[dict]:
	"""Frappe's get_transitions (overridden in hooks.py) without decisions that would be refused.

	Frappe picks transitions by role, and a per-user transition condition would also
	hide the timesheet from the approvers' inbox. So the Actions menu is filtered here.
	"""
	from frappe.model.workflow import get_transitions

	document = frappe.get_doc(frappe.parse_json(doc))
	document.load_from_db()
	transitions = get_transitions(document, raise_exception=raise_exception)

	if document.doctype != DOCTYPE or not is_enabled() or may_decide(document):
		return transitions
	return [transition for transition in transitions if transition["action"] not in (APPROVE, REJECT)]


def can_review(user: str | None = None) -> bool:
	"""True when the user may approve and reject timesheets (of others, unless admin)."""
	return _has_any_role(REVIEWER_ROLES, user)


def can_review_timesheet(doc, user: str | None = None) -> bool:
	"""True when the user may decide on this timesheet.

	System Managers decide on any timesheet and Timesheet Managers on any but their own.
	The other approver roles decide only when they are one of its approvers.
	"""
	user = user or frappe.session.user
	if is_admin(user):
		return True
	if _has_any_role((TIMESHEET_MANAGER,), user):
		return not is_own_timesheet(doc, user)
	return can_review(user) and user in get_approvers(doc)


def is_admin(user: str | None = None) -> bool:
	"""Administrator and System Manager: full rights, their own hours included."""
	return _has_any_role(ADMIN_ROLES, user)


def is_own_timesheet(doc, user: str | None = None) -> bool:
	"""True when the timesheet holds the user's own hours, or the user created it."""
	user = user or frappe.session.user
	return user in (get_employee_user(doc), doc.owner)


def _has_any_role(roles, user: str | None = None) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return bool(set(frappe.get_roles(user)) & set(roles))


# Approval
# --------
# approve_timesheet, reject_timesheet, may_decide, keep_as_sent and is_enabled are also
# what other apps call instead of submitting a timesheet themselves.


def _pending_timesheet_to_decide(timesheet: str):
	doc = frappe.get_doc(DOCTYPE, timesheet)
	doc.check_permission("read")
	if doc.docstatus != 0 or doc.get(STATE_FIELD) != PENDING:
		frappe.throw(_("Only a timesheet waiting for approval can be approved."))
	if not may_decide(doc):
		frappe.throw(_("You are not the assigned reviewer for this timesheet."), frappe.PermissionError)
	return doc


def _store_billable(doc, billable: dict):
	"""Set Is Billable on time log rows of ``doc`` (row name -> 0 or 1) and save it if that changed anything."""
	rows = {row.name: row for row in doc.time_logs}
	unknown = [name for name in billable if name not in rows]
	if unknown:
		frappe.throw(_("These time entries do not belong to this timesheet: {0}").format(", ".join(unknown)))
	flags = {}
	for row_name, value in billable.items():
		if isinstance(value, bool):
			value = int(value)
		if isinstance(value, str) and value.strip() in ("0", "1"):
			value = int(value)
		if value not in (0, 1) or isinstance(value, float):
			frappe.throw(_("Invalid billable entries"))
		flags[row_name] = value
	changed = False
	for row_name, value in flags.items():
		if cint(rows[row_name].is_billable) != value:
			rows[row_name].is_billable = value
			changed = True
	if changed:
		# a regular save recalculates the billable totals and keeps the version history
		doc.save()
		doc = frappe.get_doc(DOCTYPE, doc.name)
	return doc


def set_billable(timesheet: str, billable: dict):
	"""Store the approver's billable decision on a timesheet waiting for approval, without deciding on it."""
	return _store_billable(_pending_timesheet_to_decide(timesheet), billable or {})


def approve_timesheet(timesheet: str, billable: dict | None = None):
	"""Approve a timesheet waiting for approval, which submits it. Returns the document.

	``billable`` maps time log row names of this timesheet to 0 or 1: the approver's
	decision on what is billable, stored before the approval submits the hours.
	"""
	from frappe.model.workflow import apply_workflow

	doc = _pending_timesheet_to_decide(timesheet)
	if billable:
		doc = _store_billable(doc, billable)

	return apply_workflow(doc, APPROVE)


def keep_as_sent(timesheet: str, source) -> None:
	"""Mark a new draft as waiting for approval, like the timesheet its hours came from.

	For an approver splitting a waiting timesheet: ``source`` is that timesheet as read
	before the rows moved. The employee already sent these hours.
	"""
	if source.get(STATE_FIELD) != PENDING or not may_decide(source):
		frappe.throw(
			_("Only its approver can split a timesheet that waits for approval."), frappe.PermissionError
		)
	doc = frappe.get_doc(DOCTYPE, timesheet)
	if doc.docstatus != 0 or doc.get(STATE_FIELD) != DRAFT or doc.employee != source.employee:
		frappe.throw(_("Only a new draft of the same employee can take over hours waiting for approval."))

	frappe.db.set_value(
		DOCTYPE,
		doc.name,
		{
			STATE_FIELD: PENDING,
			"approval_requested_on": source.approval_requested_on,
			# still the employee's hours: whoever split them off must not count as their
			# author, or could not decide on them
			"owner": source.owner,
			"user": source.get("user"),
		},
		update_modified=False,
	)


# Rejection with a reason
# -----------------------


@frappe.whitelist(methods=["POST"])
def reject_timesheet(timesheet: str, reason: str):
	"""Reject a timesheet waiting for approval and store why.

	The standard workflow action reloads the document from the database before it
	applies the transition, so the reason has to be stored first. If the user may not
	reject, the transition throws and the request rolls back the reason with it.
	"""
	from frappe.model.workflow import apply_workflow, get_transitions

	reason = cstr(reason).strip()
	if not reason:
		frappe.throw(
			_("Please enter the reason for rejection, so the employee knows what to correct."),
			title=_("Rejection reason required"),
		)

	doc = frappe.get_doc(DOCTYPE, timesheet)
	doc.check_permission("read")
	if doc.get(STATE_FIELD) != PENDING:
		frappe.throw(_("Only a timesheet waiting for approval can be rejected."))
	if not can_review_timesheet(doc):
		frappe.throw(
			_(
				"Only the assigned project manager or an authorized timesheet reviewer can decide on these hours."
			),
			frappe.PermissionError,
			title=_("Not allowed"),
		)
	if is_own_timesheet(doc) and not is_admin():
		frappe.throw(
			_("You cannot approve or reject your own hours. Another approver has to review them."),
			frappe.PermissionError,
			title=_("Not allowed"),
		)
	if not any(transition.action == REJECT for transition in get_transitions(doc)):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	frappe.db.set_value(DOCTYPE, doc.name, "rejection_reason", reason, update_modified=False)
	doc = apply_workflow(frappe.get_doc(DOCTYPE, doc.name), REJECT)
	return {"workflow_state": doc.get(STATE_FIELD)}


# Notifications
# -------------


SETTINGS = "Projekt HUB Settings"
# What goes out when the setting was never saved: only a rejection tells the employee.
NOTIFICATION_DEFAULTS = {
	PENDING: {"email": False, "bell": False},
	APPROVED: {"email": False, "bell": False},
	REJECTED: {"email": True, "bell": True},
	CANCELLED: {"email": False, "bell": False},
}
_STATE_SETTING_KEY = {PENDING: "pending", APPROVED: "approved", REJECTED: "rejected", CANCELLED: "cancelled"}


def get_notification_channels(state) -> dict[str, bool]:
	"""Which channels ("email", "bell") are on for this approval state, per Projekt HUB Settings."""
	channels = dict(NOTIFICATION_DEFAULTS.get(state, {"email": False, "bell": False}))
	key = _STATE_SETTING_KEY.get(state)
	if not key:
		return channels

	for channel in channels:
		try:
			value = frappe.db.get_single_value(SETTINGS, f"{channel}_on_{key}")
		except frappe.DoesNotExistError:
			# the settings doctype is created by migrate; until then the defaults apply
			return channels
		if value is not None:
			channels[channel] = bool(cint(value))
	return channels


def notify(doc, state):
	"""Desk notification and e-mail for the people who act next. Never blocks the transition.

	Which events notify, and through which channel, is set in Projekt HUB Settings (by default
	only a rejection does). The e-mail also needs an outgoing e-mail account on the site, so a
	missing account neither fails nor shows an error.
	"""
	channels = get_notification_channels(state)
	if not (channels["email"] or channels["bell"]):
		return

	# A failure below must not leave its message on screen after a successful transition.
	saved_messages = frappe.get_message_log()
	try:
		if state == PENDING:
			recipients = get_approvers(doc)
		else:
			recipients = [get_employee_user(doc)]

		actor = frappe.session.user
		recipients = [user for user in _unique(recipients) if user and user not in (actor, "Guest")]
		if not recipients:
			return

		send_email = channels["email"] and _has_outgoing_email_account()
		for lang, users in _group_by_language(recipients).items():
			with _language(lang):
				subject, message = _render_notification(doc, state)
				if channels["bell"]:
					_create_desk_notification(doc, users, subject, message)
				if send_email:
					frappe.sendmail(
						recipients=users,
						subject=subject,
						message=message,
						reference_doctype=DOCTYPE,
						reference_name=doc.name,
					)
	except Exception:
		frappe.log_error(title=f"Timesheet approval notification failed for {doc.name}")
	finally:
		frappe.local.message_log = saved_messages


def _has_outgoing_email_account() -> bool:
	from frappe.email.doctype.email_account.email_account import EmailAccount

	return bool(EmailAccount.find_outgoing(match_by_doctype=DOCTYPE))


def get_employee_user(doc) -> str | None:
	"""The user whose hours the timesheet holds."""
	if doc.employee:
		user = frappe.db.get_value("Employee", doc.employee, "user_id")
		if user:
			return user
	return doc.get("user") or doc.owner


def get_approvers(doc) -> list[str]:
	"""Who should approve: the project manager(s), else the employee's supervisor,
	else every Timesheet Manager, Projects Manager, Project Manager, and as a last
	resort every System Manager (the first of these roles that has anyone).

	Only enabled users who may approve these hours are returned, never their employee.
	"""
	employee_user = get_employee_user(doc)

	candidates = []
	if frappe.db.has_column("Project", "project_manager"):
		projects = {row.project for row in doc.time_logs if row.project}
		if doc.parent_project:
			projects.add(doc.parent_project)
		if projects:
			candidates += frappe.get_all(
				"Project", filters={"name": ["in", sorted(projects)]}, pluck="project_manager"
			)

	if doc.employee:
		supervisor = frappe.db.get_value("Employee", doc.employee, "reports_to")
		if supervisor:
			candidates.append(frappe.db.get_value("Employee", supervisor, "user_id"))

	approvers = [
		user
		for user in _unique(candidates)
		if user and user != employee_user and _is_active_user(user) and can_review(user)
	]
	if approvers:
		return approvers

	for role in REVIEWER_ROLES:
		approvers = [user for user in _users_with_role(role) if user != employee_user]
		if approvers:
			return approvers
	return []


def _render_notification(doc, state):
	employee = escape_html(doc.employee_name or get_employee_user(doc) or "")
	reviewer = escape_html(frappe.utils.get_fullname(frappe.session.user))
	name = escape_html(doc.name)

	if state == PENDING:
		subject = _("Timesheet {0} of {1} is waiting for your approval").format(name, employee)
		intro = _("{0} sent hours for approval. Check them, then approve or reject the timesheet.").format(
			employee
		)
	elif state == APPROVED:
		subject = _("Your timesheet {0} has been approved").format(name)
		intro = _(
			"{0} approved your hours. They now count towards project costs, invoices and payroll."
		).format(reviewer)
	elif state == REJECTED:
		subject = _("Your timesheet {0} has been rejected").format(name)
		intro = _("{0} rejected your hours. Correct them and send the timesheet for approval again.").format(
			reviewer
		)
	else:
		subject = _("Your approved timesheet {0} has been cancelled").format(name)
		intro = _(
			"{0} cancelled your approved timesheet. Its hours no longer count towards project costs, invoices and payroll."
		).format(reviewer)

	period = format_date(doc.start_date)
	if doc.end_date and doc.end_date != doc.start_date:
		period = f"{period} - {format_date(doc.end_date)}"

	rows = [
		(_("Employee"), employee),
		(_("Period"), period),
		(_("Hours"), frappe.format_value(doc.total_hours, {"fieldtype": "Float"})),
	]
	if state == PENDING and doc.get("approval_requested_on"):
		rows.append((_("Sent for Approval On"), format_datetime(doc.approval_requested_on)))
	if state == REJECTED:
		rows.append((_("Rejection Reason"), escape_html(doc.rejection_reason).replace("\n", "<br>")))

	row_html = (
		'<tr><td style="padding:4px 16px 4px 0;color:#6b7280;">{0}</td>'
		'<td style="padding:4px 0;"><strong>{1}</strong></td></tr>'
	)
	table = "".join(row_html.format(label, value) for label, value in rows)
	links = [f'<a href="{get_url_to_form(DOCTYPE, doc.name)}">{_("Open the timesheet")}</a>']
	if state != PENDING:
		links.append(
			f'<a href="{get_url("/project-hub/my-time-logs")}">{_("See your hours in Projekt HUB")}</a>'
		)

	message = (
		f"<p>{intro}</p>"
		f'<table style="border-collapse:collapse;margin:12px 0;">{table}</table>'
		f"<p>{' &nbsp;·&nbsp; '.join(links)}</p>"
	)
	return subject, message


def _create_desk_notification(doc, users, subject, message):
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification

	enqueue_create_notification(
		users,
		{
			# "Alert" logs never e-mail, the e-mail above is sent separately.
			"type": "Alert",
			"document_type": DOCTYPE,
			"document_name": doc.name,
			"subject": subject,
			"email_content": message,
			"from_user": frappe.session.user,
		},
	)


def _group_by_language(users):
	default = frappe.db.get_single_value("System Settings", "language") or "en"
	groups = {}
	for user in users:
		lang = frappe.db.get_value("User", user, "language") or default
		groups.setdefault(lang, []).append(user)
	return groups


def _language(lang):
	from frappe.translate import print_language

	return print_language(lang)


def _users_with_role(role) -> list[str]:
	users = frappe.get_all(
		"Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent", distinct=True
	)
	if not users:
		return []
	return frappe.get_all(
		"User",
		filters=[
			["name", "in", users],
			["name", "not in", ("Administrator", "Guest")],
			["enabled", "=", 1],
			["user_type", "=", "System User"],
		],
		pluck="name",
		order_by="name",
	)


def _is_active_user(user) -> bool:
	return user not in ("Administrator", "Guest") and bool(frappe.db.get_value("User", user, "enabled"))


def _existing_roles(roles) -> list[str]:
	return [role for role in roles if frappe.db.exists("Role", role)]


def _unique(values):
	return list(dict.fromkeys(values))
