"""
Project Outliner API endpoints for task management.
Provides CRUD operations for tasks in a hierarchical tree view.
"""

from math import isfinite

import frappe
from frappe import _
from frappe.core.doctype.file.utils import get_content_hash
from frappe.utils import cint, cstr, flt, getdate, today

from erpnext_projekt_hub import request_queue, timesheet_approval
from erpnext_projekt_hub.access import (
	PROJEKT_HUB_ROLE,
	can_plan_for_others,
	get_projekt_hub_user_names,
	require_project_hub_access,
)
from erpnext_projekt_hub.events.task_events import _walk_ancestors
from erpnext_projekt_hub.events.todo_events import sync_task_todo_dates
from erpnext_projekt_hub.overrides.task import compute_is_overdue


def _get_incomplete_subtasks(task_name: str) -> list:
	"""
	Get all incomplete subtasks (recursively) for a given task.
	Returns list of dicts with name and subject.
	"""
	incomplete = []

	subtasks = frappe.get_all(
		"Task", filters={"parent_task": task_name}, fields=["name", "subject", "status"]
	)

	for subtask in subtasks:
		if subtask["status"] not in ["Completed", "Cancelled"]:
			incomplete.append({"name": subtask["name"], "subject": subtask["subject"]})
		# Check children recursively
		incomplete.extend(_get_incomplete_subtasks(subtask["name"]))

	return incomplete


def _parse_filter_values(value):
	"""Normalize filters coming from query string / list."""
	if value in (None, "", "__all__"):
		return []

	# Already a list/tuple
	if isinstance(value, list | tuple):
		return [str(v) for v in value if v]

	# Try JSON first
	if isinstance(value, str):
		try:
			parsed = frappe.parse_json(value)
			if isinstance(parsed, list):
				return [str(v) for v in parsed if v]
		# Fall back to comma separated values
		except Exception:
			return [v.strip() for v in value.split(",") if v.strip()]

	return []


def _include_missing_parents(tasks: list, project: str, fields: list[str]) -> list:
	"""
	When filters exclude some parents we still want to return them so the tree structure
	is not broken. This function fetches any missing ancestor tasks for the given project.
	"""
	if not tasks:
		return []

	task_names = {task.name for task in tasks}
	parent_names = {
		task.parent_task for task in tasks if task.parent_task and task.parent_task not in task_names
	}

	while parent_names:
		missing_parents = list(parent_names)
		parent_docs = frappe.get_all(
			"Task",
			filters={"name": ["in", missing_parents], "project": project},
			fields=fields,
		)

		if not parent_docs:
			break

		tasks.extend(parent_docs)
		task_names.update({p.name for p in parent_docs})

		# Look for next level parents
		parent_names = {
			p.parent_task for p in parent_docs if p.parent_task and p.parent_task not in task_names
		}

	return tasks


@frappe.whitelist()
def get_projects():
	"""
	Get list of projects based on user role:
	- Projects Manager / System Manager: sees all projects (except Cancelled)
	- Projects User: sees projects with assigned tasks, completed tasks they handled, or membership

	Returns projects grouped by status (active vs on hold vs completed).
	"""
	require_project_hub_access()
	user = frappe.session.user
	user_roles = frappe.get_roles(user)

	# Check if user has manager role
	is_manager = (
		"Projects Manager" in user_roles or "System Manager" in user_roles or "Administrator" in user_roles
	)

	# Base filters - exclude Cancelled and Template projects
	filters = {"status": ["not in", ["Cancelled", "Template"]]}

	if is_manager:
		# Managers see all non-cancelled projects
		projects = frappe.get_all(
			"Project",
			filters=filters,
			fields=[
				"name",
				"project_name",
				"status",
				"percent_complete",
				"expected_start_date",
				"expected_end_date",
				"priority",
				"project_manager",
				"customer",
			],
			order_by="status asc, modified desc",
		)
	else:
		# Regular users - get projects where they have tasks or are members

		# Include projects where completed assignments have already been closed.
		projects_with_tasks = frappe.db.sql(
			"""
			SELECT DISTINCT t.project
			FROM `tabTask` t
			WHERE t.project IS NOT NULL
			AND (t._assign LIKE %s OR t.completed_by = %s)
		""",
			(f"%{user}%", user),
			as_dict=True,
		)

		project_names_from_tasks = [p["project"] for p in projects_with_tasks if p["project"]]

		# 2. Get projects where user is a member (via Project User child table)
		projects_as_member = frappe.db.sql(
			"""
			SELECT DISTINCT pu.parent as project
			FROM `tabProject User` pu
			WHERE pu.user = %s
			AND pu.parenttype = 'Project'
		""",
			(user,),
			as_dict=True,
		)

		project_names_from_membership = [p["project"] for p in projects_as_member if p["project"]]

		# Combine both lists
		all_user_projects = list(set(project_names_from_tasks + project_names_from_membership))

		if not all_user_projects:
			return {"active": [], "on_hold": [], "completed": [], "is_manager": False}

		# Get project details
		projects = frappe.get_all(
			"Project",
			filters={"name": ["in", all_user_projects], "status": ["not in", ["Cancelled", "Template"]]},
			fields=[
				"name",
				"project_name",
				"status",
				"percent_complete",
				"expected_start_date",
				"expected_end_date",
				"priority",
				"project_manager",
				"customer",
			],
			order_by="status asc, modified desc",
		)

	# Resolve project_manager emails to full names in one batch
	manager_emails = list({p["project_manager"] for p in projects if p.get("project_manager")})
	manager_names = {}
	if manager_emails:
		rows = frappe.get_all(
			"User",
			filters={"name": ["in", manager_emails]},
			fields=["name", "full_name"],
		)
		manager_names = {r["name"]: r["full_name"] for r in rows}

	# Resolve customer names and logos in one batch
	customer_ids = list({p["customer"] for p in projects if p.get("customer")})
	customer_data = {}
	if customer_ids:
		rows = frappe.get_all(
			"Customer",
			filters={"name": ["in", customer_ids]},
			fields=["name", "customer_name", "image"],
		)
		customer_data = {r["name"]: {"customer_name": r["customer_name"], "image": r["image"]} for r in rows}

	project_names = [project["name"] for project in projects]
	completion_users_by_project = {}
	completion_user_names = {}
	if project_names:
		completion_rows = frappe.get_all(
			"Task",
			filters={
				"project": ["in", project_names],
				"status": "Completed",
				"completed_by": ["is", "set"],
			},
			fields=["project", "completed_by"],
		)
		completion_user_emails = list({row.completed_by for row in completion_rows})
		if completion_user_emails:
			completion_user_names = {
				row.name: row.full_name
				for row in frappe.get_all(
					"User",
					filters={"name": ["in", completion_user_emails]},
					fields=["name", "full_name"],
				)
			}
		for row in completion_rows:
			completion_users_by_project.setdefault(row.project, set()).add(row.completed_by)

	# Add task count, user's task count, assigned users count, and next milestone for each project
	for project in projects:
		project["completed_by_users"] = sorted(completion_users_by_project.get(project["name"], set()))
		project["project_manager_name"] = manager_names.get(
			project.get("project_manager"), project.get("project_manager")
		)
		cdata = customer_data.get(project.get("customer"), {})
		project["customer_name"] = cdata.get("customer_name")
		project["customer_image"] = cdata.get("image")
		project["completed_by_user_names"] = {
			user: completion_user_names.get(user, user) for user in project["completed_by_users"]
		}
		project["task_count"] = frappe.db.count(
			"Task", {"project": project["name"], "status": ["!=", "Cancelled"]}
		)

		# Count user's assigned tasks in this project
		if not is_manager:
			user_tasks = frappe.db.sql(
				"""
				SELECT COUNT(*) as count
				FROM `tabTask`
				WHERE project = %s AND _assign LIKE %s AND status != 'Cancelled'
			""",
				(project["name"], f"%{user}%"),
				as_dict=True,
			)
			project["user_task_count"] = user_tasks[0]["count"] if user_tasks else 0

		# Count unique assigned users in project tasks
		assigned_users_result = frappe.db.sql(
			"""
			SELECT _assign
			FROM `tabTask`
			WHERE project = %s AND _assign IS NOT NULL AND _assign != '[]'
		""",
			(project["name"],),
			as_dict=True,
		)

		unique_users = set()
		for row in assigned_users_result:
			if row.get("_assign"):
				try:
					import json

					users = json.loads(row["_assign"])
					if isinstance(users, list):
						unique_users.update(users)
				except Exception:
					pass
		project["assigned_users_count"] = len(unique_users)

		# Get next milestone (closest future milestone_date)
		next_milestone = frappe.db.sql(
			"""
			SELECT name, milestone_name, milestone_date
			FROM `tabProject Milestone`
			WHERE project = %s
			AND milestone_date >= CURDATE()
			ORDER BY milestone_date ASC
			LIMIT 1
		""",
			(project["name"],),
			as_dict=True,
		)

		if next_milestone:
			project["next_milestone"] = next_milestone[0]["milestone_name"]
			project["next_milestone_date"] = next_milestone[0]["milestone_date"]
			# Calculate days remaining
			from frappe.utils import date_diff, today

			project["days_to_milestone"] = date_diff(next_milestone[0]["milestone_date"], today())
		else:
			project["next_milestone"] = None
			project["next_milestone_date"] = None
			project["days_to_milestone"] = None

	# Separate active, on hold and completed projects
	active_projects = [p for p in projects if p["status"] not in ("On hold", "Completed")]
	on_hold_projects = [p for p in projects if p["status"] == "On hold"]
	completed_projects = [p for p in projects if p["status"] == "Completed"]

	return {
		"active": active_projects,
		"on_hold": on_hold_projects,
		"completed": completed_projects,
		"is_manager": is_manager,
	}


def _get_customer_contact(contact_name: str | None) -> dict:
	"""Return contact details (name/email/phone) for the given Contact, if any."""
	if not contact_name:
		return {}

	contact = frappe.db.get_value(
		"Contact", contact_name, ["full_name", "email_id", "phone", "mobile_no"], as_dict=True
	)
	if not contact:
		return {}

	return {
		"customer_contact_name": contact.get("full_name"),
		"customer_contact_email": contact.get("email_id"),
		"customer_contact_phone": contact.get("phone") or contact.get("mobile_no"),
	}


def _is_project_manager_user(project_doc, user: str | None = None) -> bool:
	"""Return True when current user can access manager-only project views."""
	current_user = user or frappe.session.user
	user_roles = frappe.get_roles(current_user)
	if (
		"Projects Manager" in user_roles
		or "System Manager" in user_roles
		or "Administrator" in user_roles
		or "Project Manager" in user_roles
	):
		return True

	project_manager_field = getattr(project_doc, "project_manager", None)
	return bool(project_manager_field and project_manager_field == current_user)


@frappe.whitelist()
def get_project_requests(project: str):
	"""Return customer/change requests linked to a project."""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	project_doc = frappe.get_doc("Project", project)
	if not project_doc.has_permission("read"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	customer_requests = frappe.get_list(
		"Customer Request",
		filters={"project": project},
		fields=[
			"name",
			"subject",
			"customer",
			"request_date",
			"source",
			"requested_by",
			"notes",
			"business_value",
			"analysis",
			"workflow_state",
			"state_changed_on",
			"estimated_hours",
			"estimated_amount",
			"currency",
			"quotation",
			"change_request",
			"analyst",
			"owner",
			"modified",
		],
		order_by="modified desc",
	)
	employee_ids = list({row.requested_by for row in customer_requests if row.requested_by})
	employee_names = {}
	if employee_ids:
		employee_names = dict(
			frappe.get_all(
				"Employee",
				filters={"name": ["in", employee_ids]},
				fields=["name", "employee_name"],
				as_list=True,
				ignore_permissions=True,
			)
		)
	can_create_change_request = frappe.has_permission("Change Request", "create")
	can_edit_analysis = _can_edit_analysis(ANALYSIS_STATE)
	for row in customer_requests:
		row.requested_by_name = employee_names.get(row.requested_by) or row.requested_by
		row.can_create_change_request = bool(
			can_create_change_request and row.workflow_state == "Accepted" and not row.change_request
		)
		row.can_edit_analysis = can_edit_analysis and row.workflow_state == ANALYSIS_STATE
	_set_workflow_actions("Customer Request", customer_requests, skip_next_states=(CONVERTED_STATE,))
	change_requests = frappe.get_list(
		"Change Request",
		filters={"project": project},
		fields=[
			"name",
			"subject",
			"customer",
			"customer_request",
			"workflow_state",
			"approved_hours",
			"approved_amount",
			"currency",
			"quotation",
			"task",
			"realization_assignee",
			"approved_scope",
			"state_changed_on",
			"creation",
			"modified",
		],
		order_by="modified desc",
	)
	_set_workflow_actions("Change Request", change_requests)
	_set_change_request_tasks(change_requests)
	_set_analysts_and_attachments("Customer Request", customer_requests)
	_set_analysts_and_attachments("Change Request", change_requests)

	return {
		"project": {
			"name": project_doc.name,
			"project_name": project_doc.project_name,
			"customer": project_doc.customer,
		},
		"customer_requests": customer_requests,
		"change_requests": change_requests,
	}


def _set_analysts_and_attachments(doctype, requests):
	"""Add the request assignee's full name and its attachments to each row."""
	fieldname = "analyst" if doctype == "Customer Request" else "realization_assignee"
	name_field = "analyst_name" if doctype == "Customer Request" else "realization_assignee_name"
	assignees = list({row.get(fieldname) for row in requests if row.get(fieldname)})
	full_names = {}
	if assignees:
		full_names = dict(
			frappe.get_all(
				"User",
				filters={"name": ["in", assignees]},
				fields=["name", "full_name"],
				as_list=True,
				ignore_permissions=True,
			)
		)

	attachments = request_queue.get_attachments(doctype, [row.name for row in requests])
	for row in requests:
		assignee = row.get(fieldname)
		row[name_field] = full_names.get(assignee) or assignee
		row.attachments = attachments.get(row.name, [])


ANALYSIS_STATE = "To Analyze"
CONVERTED_STATE = "Converted"


def _set_workflow_actions(doctype, rows, skip_next_states=()):
	"""Attach the workflow actions the current user may take on each row.

	Mirrors frappe.model.workflow.get_transitions, but reads the workflow once
	and loads a document only for transitions that carry a condition.
	"""
	from frappe.model.workflow import get_workflow_name, is_transition_condition_satisfied

	workflow_name = get_workflow_name(doctype)
	transitions = []
	if workflow_name:
		roles = set(frappe.get_roles())
		workflow = frappe.get_cached_doc("Workflow", workflow_name)
		transitions = [t for t in workflow.transitions if t.allowed in roles]

	for row in rows:
		actions = []
		seen = set()
		doc = None
		for transition in transitions:
			if transition.state != row.workflow_state or transition.action in seen:
				continue
			# A Customer Request is converted through create_change_request, which
			# also creates the Change Request; marking it by hand would leave none.
			if transition.next_state in skip_next_states:
				continue
			if transition.condition:
				doc = doc or frappe.get_doc(doctype, row.name)
				if not is_transition_condition_satisfied(transition, doc):
					continue
			seen.add(transition.action)
			actions.append({"action": transition.action, "next_state": transition.next_state})
		row.actions = actions


def _set_change_request_tasks(change_requests):
	"""Attach the status and progress of the task each Change Request created.

	Read without Task permissions on purpose: whoever may read a change request
	sees its task's status and progress, and a user without Task access must not
	lose the whole requests view to a PermissionError.
	"""
	task_names = [row.task for row in change_requests if row.task]
	tasks = {}
	if task_names:
		tasks = {
			task.name: task
			for task in frappe.get_all(
				"Task",
				filters={"name": ["in", task_names]},
				fields=["name", "subject", "status", "progress"],
				ignore_permissions=True,
			)
		}

	for row in change_requests:
		task = tasks.get(row.task)
		row.task_subject = task.subject if task else None
		row.task_status = task.status if task else None
		row.task_progress = task.progress if task else None


def _can_edit_analysis(workflow_state):
	"""Return True when the current user may write the analysis of a request in this state.

	Only a request waiting for analysis takes its analysis from the Projekt HUB
	UI, and only from the roles the workflow lets edit that state (Desk applies
	the same rule to the form).
	"""
	from frappe.model.workflow import get_workflow_name

	if workflow_state != ANALYSIS_STATE:
		return False
	if not frappe.has_permission("Customer Request", "write"):
		return False

	workflow_name = get_workflow_name("Customer Request")
	if not workflow_name:
		return True
	workflow = frappe.get_cached_doc("Workflow", workflow_name)
	editor_roles = {row.allow_edit for row in workflow.states if row.state == workflow_state}
	return bool(editor_roles & set(frappe.get_roles()))


def _is_conversion_action(request, action):
	from frappe.model.workflow import get_workflow_name

	workflow_name = get_workflow_name(request.doctype)
	if not workflow_name:
		return False
	workflow = frappe.get_cached_doc("Workflow", workflow_name)
	return any(
		t.state == request.workflow_state and t.action == action and t.next_state == CONVERTED_STATE
		for t in workflow.transitions
	)


def _parse_estimate(fieldname: str, value):
	"""Return a validated estimate value, preserving empty strings as zero."""
	if value is None:
		return None
	if isinstance(value, str) and not value.strip():
		return 0

	try:
		number = float(value)
	except (TypeError, ValueError):
		number = None

	if number is None or not isfinite(number):
		message = (
			"Enter a valid amount" if fieldname == "estimated_amount" else "Enter a valid number of hours"
		)
		frappe.throw(_(message), frappe.ValidationError)
	if number < 0:
		label = "Estimated Amount" if fieldname == "estimated_amount" else "Estimated Hours"
		frappe.throw(_("{0} cannot be negative").format(_(label)), frappe.ValidationError)

	return flt(value)


@frappe.whitelist(methods=["POST"])
def apply_customer_request_action(name: str, action: str):
	"""Move a Customer Request along its workflow from the Projekt HUB UI."""
	from frappe.model.workflow import apply_workflow

	require_project_hub_access()
	if not name or not action:
		frappe.throw(_("Customer Request and action are required"))

	request = frappe.get_doc("Customer Request", name)
	request.check_permission("write")
	if _is_conversion_action(request, action):
		frappe.throw(_("Use Create Change Request to convert a Customer Request."))
	request = apply_workflow(request, action)

	return {"name": request.name, "workflow_state": request.workflow_state}


@frappe.whitelist(methods=["POST"])
def update_customer_request_analysis(
	name: str,
	analysis: str | None = None,
	estimated_hours: str | None = None,
	currency: str | None = None,
	estimated_amount: str | None = None,
):
	"""Save the analysis and estimate of a Customer Request waiting for analysis.

	A field left out (None) keeps its value; an empty string clears it. The
	quotation is not part of it: it can be linked only once the request is quoted.
	"""
	require_project_hub_access()
	if not name:
		frappe.throw(_("Customer Request is required"))

	request = frappe.get_doc("Customer Request", name)
	request.check_permission("write")
	if not _can_edit_analysis(request.workflow_state):
		frappe.throw(
			_("The analysis can only be edited while the request waits for analysis."),
			frappe.PermissionError,
		)

	if analysis is not None:
		request.analysis = analysis
	for fieldname, value in (("estimated_hours", estimated_hours), ("estimated_amount", estimated_amount)):
		if value is None:
			continue
		request.set(fieldname, _parse_estimate(fieldname, value))
	if currency is not None:
		request.currency = currency or None
	if request.estimated_amount and not request.currency:
		frappe.throw(_("Currency is required when amount is provided"))

	request.save()

	return {
		"name": request.name,
		"analysis": request.analysis,
		"estimated_hours": request.estimated_hours,
		"currency": request.currency,
		"estimated_amount": request.estimated_amount,
	}


@frappe.whitelist(methods=["POST"])
def apply_change_request_action(name: str, action: str):
	"""Move a Change Request along its workflow from the Projekt HUB UI.

	Approving it creates the project task, which moves it on to Task Created.
	"""
	from frappe.model.workflow import apply_workflow

	require_project_hub_access()
	if not name or not action:
		frappe.throw(_("Change Request and action are required"))

	change_request = frappe.get_doc("Change Request", name)
	change_request.check_permission("write")
	change_request = apply_workflow(change_request, action)

	return {
		"name": change_request.name,
		"workflow_state": change_request.workflow_state,
		"task": change_request.task,
	}


@frappe.whitelist(methods=["POST"])
def take_customer_request(name: str):
	"""Deprecated: use request_queue.take_for_analysis. Kept for external callers."""
	require_project_hub_access()
	return request_queue.take_for_analysis("Customer Request", name)


@frappe.whitelist(methods=["POST"])
def release_customer_request(name: str):
	"""Deprecated: use request_queue.release_analysis. Kept for external callers."""
	require_project_hub_access()
	return request_queue.release_analysis("Customer Request", name)


@frappe.whitelist(methods=["POST"])
def create_change_request_from_customer_request(name: str):
	"""Create the Change Request of an accepted Customer Request."""
	require_project_hub_access()
	if not name:
		frappe.throw(_("Customer Request is required"))
	if not frappe.has_permission("Change Request", "create"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	request = frappe.get_doc("Customer Request", name)
	request.check_permission("write")
	change_request = request.create_change_request()

	return {"name": request.name, "workflow_state": request.workflow_state, "change_request": change_request}


@frappe.whitelist()
def create_customer_request(
	project: str,
	subject: str,
	request_date: str | None = None,
	source: str | None = None,
	requested_by: str | None = None,
	notes: str | None = None,
	business_value: str | None = None,
	analysis: str | None = None,
	estimated_hours: str | None = None,
	currency: str | None = None,
	estimated_amount: str | None = None,
):
	"""Create a Customer Request from the Projekt HUB UI."""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))
	if not subject:
		frappe.throw(_("Subject is required"))
	if not frappe.has_permission("Customer Request", "create"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	project_doc = frappe.get_doc("Project", project)
	if not project_doc.has_permission("read"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if not project_doc.customer:
		frappe.throw(_("Project must have a customer"))

	request = frappe.get_doc(
		{
			"doctype": "Customer Request",
			"project": project_doc.name,
			"customer": project_doc.customer,
			"subject": subject,
		}
	)
	for fieldname, value in {
		"request_date": request_date,
		"source": source,
		"requested_by": requested_by,
		"notes": notes,
		"business_value": business_value,
		"analysis": analysis,
		"estimated_hours": estimated_hours,
		"currency": currency,
		"estimated_amount": estimated_amount,
	}.items():
		if value not in (None, ""):
			request.set(fieldname, value)

	request.insert()

	return {
		"name": request.name,
		"project": request.project,
		"customer": request.customer,
		"subject": request.subject,
	}


@frappe.whitelist()
def search_requested_by(project: str, txt: str | None = None):
	"""Search employees that can be used in the Requested By field."""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	project_doc = frappe.get_doc("Project", project)
	if not project_doc.has_permission("read"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	filters = {"status": "Active"}
	if project_doc.company:
		filters["company"] = project_doc.company

	or_filters = []
	if txt:
		term = f"%{txt}%"
		or_filters = [
			["name", "like", term],
			["employee_name", "like", term],
			["user_id", "like", term],
		]

	employees = frappe.get_all(
		"Employee",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "employee_name", "user_id"],
		order_by="employee_name asc, name asc",
		limit_page_length=50,
		ignore_permissions=True,
	)

	return [
		{
			"value": employee.name,
			"label": employee.employee_name or employee.name,
			"description": employee.user_id or "",
		}
		for employee in employees
	]


@frappe.whitelist()
def get_customer_request_dropdown_options(project: str):
	"""Return dropdown options used by the Customer Request modal."""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	project_doc = frappe.get_doc("Project", project)
	if not project_doc.has_permission("read"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	currencies = frappe.get_all(
		"Currency",
		fields=["name"],
		order_by="name asc",
		limit_page_length=200,
		ignore_permissions=True,
	)

	quotation_filters = {"docstatus": ["<", 2]}
	if project_doc.customer:
		quotation_filters.update({"quotation_to": "Customer", "party_name": project_doc.customer})

	quotations = frappe.get_all(
		"Quotation",
		filters=quotation_filters,
		fields=["name", "title", "transaction_date", "grand_total", "currency"],
		order_by="modified desc",
		limit_page_length=50,
	)

	return {
		"currencies": [{"value": currency.name, "label": currency.name} for currency in currencies],
		"quotations": [
			{
				"value": quotation.name,
				"label": quotation.title or quotation.name,
				"description": quotation.name,
			}
			for quotation in quotations
		],
	}


@frappe.whitelist()
def get_project_tasks(
	project: str,
	status: str | None = None,
	priority: str | None = None,
	assignee: str | None = None,
	due_today: int | None = None,
	overdue: int | None = None,
	search: str | None = None,
	apply_default_status_filter: int = 1,
):
	"""
	Get all tasks for a project with hierarchical structure.
	Returns tasks sorted by parent and idx for tree building.
	"""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	apply_default_status_filter = cint(apply_default_status_filter)
	due_today = cint(due_today)
	overdue = cint(overdue)

	# Get project details
	project_doc = frappe.get_doc("Project", project)

	fields = [
		"name",
		"subject",
		"status",
		"priority",
		"parent_task",
		"is_group",
		"is_milestone",
		"milestone",
		"exp_start_date",
		"exp_end_date",
		"progress",
		"expected_time",
		"description",
		"_assign",
		"idx",
		"creation",
		"modified",
		"project",
		"is_blocked",
		"completed_by",
	]

	task_filters = {"project": project}
	or_filters = []

	# Status filter
	status_list = _parse_filter_values(status)
	if status is not None:
		if status_list:
			task_filters["status"] = ["in", status_list]
		elif not apply_default_status_filter:
			# Explicit request to avoid default filter -> no status filter
			pass
	if "status" not in task_filters and apply_default_status_filter:
		task_filters["status"] = ["not in", ["Completed", "Cancelled", "Closed", "Template"]]

	# Priority filter
	priority_list = _parse_filter_values(priority)
	if priority_list:
		task_filters["priority"] = ["in", priority_list]

	# Assignee filter (_assign is stored as JSON text)
	if assignee:
		task_filters["_assign"] = ["like", f"%{assignee}%"]

	# Date filters
	if due_today:
		task_filters["exp_end_date"] = today()
	elif overdue:
		task_filters["exp_end_date"] = ["<", today()]
		# Unless caller specified otherwise, keep excluding closed statuses
		if "status" not in task_filters and apply_default_status_filter:
			task_filters["status"] = ["not in", ["Completed", "Cancelled", "Closed", "Template"]]

	# Search filter
	if search:
		or_filters = [
			["subject", "like", f"%{search}%"],
			["description", "like", f"%{search}%"],
			["name", "like", f"%{search}%"],
		]

	# Get filtered tasks for this project
	tasks = frappe.get_all(
		"Task",
		filters=task_filters,
		or_filters=or_filters,
		fields=fields,
		order_by="parent_task, idx, creation",
	)

	# Keep tree structure by including missing parents
	tasks = _include_missing_parents(tasks, project, fields)

	# Attach dependencies (Task Depends On child table) for the timeline view
	task_names = [t["name"] for t in tasks]
	depends_map = {}
	if task_names:
		for row in frappe.get_all(
			"Task Depends On",
			filters={"parent": ["in", task_names], "parenttype": "Task"},
			fields=["parent", "task"],
		):
			if row.task:
				depends_map.setdefault(row.parent, []).append(row.task)

	for task in tasks:
		task["is_overdue"] = compute_is_overdue(task)
		task["depends_on"] = depends_map.get(task["name"], [])

	# Deterministic sort
	tasks = sorted(
		tasks,
		key=lambda t: (
			t.get("parent_task") or "",
			t.get("idx") or 0,
			str(t.get("creation") or ""),
		),
	)

	# Get total hours from timesheets
	total_hours = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(tsd.hours), 0) as total_hours
		FROM `tabTimesheet Detail` tsd
		INNER JOIN `tabTimesheet` ts ON tsd.parent = ts.name
		WHERE tsd.project = %s AND ts.docstatus < 2
	""",
		project,
		as_dict=1,
	)

	# Get estimated hours from tasks
	estimated_hours = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(expected_time), 0) as estimated_hours
		FROM `tabTask`
		WHERE project = %s
	""",
		project,
		as_dict=1,
	)

	# Get customer name, logo and primary contact if customer is set
	customer_name = None
	customer_image = None
	customer_primary_contact = None
	if project_doc.customer:
		cdata = frappe.db.get_value(
			"Customer",
			project_doc.customer,
			["customer_name", "image", "customer_primary_contact"],
			as_dict=True,
		)
		if cdata:
			customer_name = cdata.get("customer_name")
			customer_image = cdata.get("image")
			customer_primary_contact = cdata.get("customer_primary_contact")

	customer_contact = _get_customer_contact(customer_primary_contact)
	project_manager = project_doc.get("project_manager")

	task_counts = frappe.db.sql(
		"""
		SELECT
			COUNT(*) AS total_tasks,
			SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed_tasks
		FROM `tabTask`
		WHERE project = %s AND COALESCE(is_group, 0) = 0 AND status != 'Cancelled'
		""",
		project,
		as_dict=True,
	)[0]

	return {
		"project": {
			"name": project_doc.name,
			"project_name": project_doc.project_name,
			"status": project_doc.status,
			"percent_complete": project_doc.percent_complete,
			"expected_start_date": project_doc.expected_start_date,
			"expected_end_date": project_doc.expected_end_date,
			"actual_start_date": getattr(project_doc, "actual_start_date", None),
			"actual_end_date": getattr(project_doc, "actual_end_date", None),
			"customer": project_doc.customer,
			"customer_name": customer_name,
			"customer_image": customer_image,
			**customer_contact,
			"project_manager": project_manager,
			# get_fullname() of an empty value is the signed-in user
			"project_manager_name": frappe.utils.get_fullname(project_manager) if project_manager else None,
			"documentation_url": getattr(project_doc, "documentation_url", None),
			"notes": getattr(project_doc, "notes", None),
			"total_hours": total_hours[0].get("total_hours", 0) if total_hours else 0,
			"estimated_hours": estimated_hours[0].get("estimated_hours", 0) if estimated_hours else 0,
			"is_manager": _is_project_manager_user(project_doc),
			"total_tasks": cint(task_counts.total_tasks),
			"completed_tasks": cint(task_counts.completed_tasks),
		},
		"tasks": tasks,
	}


@frappe.whitelist()
def get_project_financials(project: str):
	"""Return financial KPIs and reported hours breakdown for a project."""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	project_doc = frappe.get_doc("Project", project)
	if not _is_project_manager_user(project_doc):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	hours_by_user = frappe.db.sql(
		"""
		SELECT
			ts.employee,
			ts.employee_name,
			ts.owner AS user_email,
			COALESCE(SUM(tsd.hours), 0) AS hours,
			ts.docstatus
		FROM `tabTimesheet Detail` tsd
		INNER JOIN `tabTimesheet` ts ON tsd.parent = ts.name
		WHERE tsd.project = %s AND ts.docstatus < 2
		GROUP BY ts.employee, ts.employee_name, ts.owner, ts.docstatus
		ORDER BY hours DESC
		""",
		project,
		as_dict=True,
	)

	submitted_hours = 0.0
	draft_hours = 0.0
	hours_map = {}
	for row in hours_by_user:
		key = row["employee"] or row["user_email"] or row["employee_name"] or "Unknown"
		label = row["employee_name"] or row["user_email"] or row["employee"] or "Unknown"
		if key not in hours_map:
			hours_map[key] = {"label": label, "submitted": 0.0, "draft": 0.0}
		if row["docstatus"] == 1:
			hours_map[key]["submitted"] += float(row["hours"])
			submitted_hours += float(row["hours"])
		else:
			hours_map[key]["draft"] += float(row["hours"])
			draft_hours += float(row["hours"])

	hours_per_user = sorted(
		[
			{
				"user": user_key,
				"label": values["label"],
				"submitted": round(values["submitted"], 2),
				"draft": round(values["draft"], 2),
				"total": round(values["submitted"] + values["draft"], 2),
			}
			for user_key, values in hours_map.items()
		],
		key=lambda row: row["total"],
		reverse=True,
	)

	estimated_hours_result = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(expected_time), 0) AS estimated_hours
		FROM `tabTask`
		WHERE project = %s
		""",
		project,
		as_dict=True,
	)
	estimated_hours = float(
		(estimated_hours_result[0]["estimated_hours"] if estimated_hours_result else 0) or 0
	)

	total_reported_hours = round(submitted_hours + draft_hours, 2)
	hourly_cost_rate = _get_execution_hourly_cost_rate()
	estimated_costing = float(getattr(project_doc, "estimated_costing", 0) or 0)
	total_costing_amount = float(getattr(project_doc, "total_costing_amount", 0) or 0)
	budget_total_hours = estimated_costing / hourly_cost_rate if hourly_cost_rate else 0
	budget_used_hours = total_costing_amount / hourly_cost_rate if hourly_cost_rate else 0
	budget_remaining_hours = (
		max(estimated_costing - total_costing_amount, 0) / hourly_cost_rate if hourly_cost_rate else 0
	)
	budget_hours_progress = (
		min(100, round((budget_used_hours / budget_total_hours) * 100)) if budget_total_hours else 0
	)

	return {
		"estimated_costing": estimated_costing,
		"total_costing_amount": total_costing_amount,
		"total_purchase_cost": float(getattr(project_doc, "total_purchase_cost", 0) or 0),
		"gross_margin": float(getattr(project_doc, "gross_margin", 0) or 0),
		"per_gross_margin": float(getattr(project_doc, "per_gross_margin", 0) or 0),
		"total_sales_amount": float(getattr(project_doc, "total_sales_amount", 0) or 0),
		"estimated_hours": estimated_hours,
		"total_hours": total_reported_hours,
		"submitted_hours": round(submitted_hours, 2),
		"draft_hours": round(draft_hours, 2),
		"hourly_cost_rate": round(hourly_cost_rate, 2),
		"budget_total_hours": round(budget_total_hours, 2),
		"budget_used_hours": round(budget_used_hours, 2),
		"budget_remaining_hours": round(budget_remaining_hours, 2),
		"budget_hours_progress": budget_hours_progress,
		"hours_per_user": hours_per_user,
	}


def _get_execution_hourly_cost_rate() -> float:
	for activity_type in ("Wykonanie", "Execution"):
		rates = frappe.get_all(
			"Activity Cost",
			filters={"activity_type": activity_type, "costing_rate": [">", 0]},
			fields=["costing_rate"],
		)
		if rates:
			return sum(float(row.costing_rate or 0) for row in rates) / len(rates)

	for activity_type in ("Wykonanie", "Execution"):
		rate = frappe.db.get_value("Activity Type", {"activity_type": activity_type}, "costing_rate")
		if rate:
			return float(rate)

	return 0.0


@frappe.whitelist()
def update_project(
	project: str,
	expected_start_date: str | None = None,
	expected_end_date: str | None = None,
	documentation_url: str | None = None,
	notes: str | None = None,
):
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	project_doc = frappe.get_doc("Project", project)

	current_user = frappe.session.user
	has_write = frappe.has_permission("Project", "write", doc=project_doc)
	is_assigned_manager = bool(getattr(project_doc, "project_manager", None) == current_user)
	if not has_write and not is_assigned_manager:
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	if expected_start_date == "":
		expected_start_date = None
	if expected_end_date == "":
		expected_end_date = None
	documentation_url_cleared = documentation_url == ""
	if documentation_url == "":
		documentation_url = None

	# Track if user explicitly passed empty string to clear the notes field
	# (separate "not provided" from "clear")
	notes_cleared = notes == ""
	if notes_cleared:
		notes = None

	# Update fields directly in database to avoid triggering notifications
	if expected_start_date is not None:
		frappe.db.set_value("Project", project, "expected_start_date", expected_start_date)
	if expected_end_date is not None:
		frappe.db.set_value("Project", project, "expected_end_date", expected_end_date)
	if documentation_url is not None or documentation_url_cleared:
		frappe.db.set_value("Project", project, "documentation_url", documentation_url)
	if notes is not None or notes_cleared:
		# Write even if notes is None - this handles explicit clear requests
		frappe.db.set_value("Project", project, "notes", notes)

	# Get updated project data
	project_doc.reload()

	total_hours = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(tsd.hours), 0) as total_hours
		FROM `tabTimesheet Detail` tsd
		INNER JOIN `tabTimesheet` ts ON tsd.parent = ts.name
		WHERE tsd.project = %s AND ts.docstatus < 2
	""",
		project,
		as_dict=1,
	)

	estimated_hours = frappe.db.sql(
		"""
		SELECT COALESCE(SUM(expected_time), 0) as estimated_hours
		FROM `tabTask`
		WHERE project = %s
	""",
		project,
		as_dict=1,
	)

	customer_name = None
	customer_image = None
	customer_primary_contact = None
	if project_doc.customer:
		cdata = frappe.db.get_value(
			"Customer",
			project_doc.customer,
			["customer_name", "image", "customer_primary_contact"],
			as_dict=True,
		)
		if cdata:
			customer_name = cdata.get("customer_name")
			customer_image = cdata.get("image")
			customer_primary_contact = cdata.get("customer_primary_contact")

	customer_contact = _get_customer_contact(customer_primary_contact)

	return {
		"name": project_doc.name,
		"project_name": project_doc.project_name,
		"status": project_doc.status,
		"percent_complete": project_doc.percent_complete,
		"expected_start_date": project_doc.expected_start_date,
		"expected_end_date": project_doc.expected_end_date,
		"actual_start_date": getattr(project_doc, "actual_start_date", None),
		"actual_end_date": getattr(project_doc, "actual_end_date", None),
		"customer": project_doc.customer,
		"customer_name": customer_name,
		"customer_image": customer_image,
		**customer_contact,
		"documentation_url": getattr(project_doc, "documentation_url", None),
		"notes": getattr(project_doc, "notes", None),
		"total_hours": total_hours[0].get("total_hours", 0) if total_hours else 0,
		"estimated_hours": estimated_hours[0].get("estimated_hours", 0) if estimated_hours else 0,
		"is_manager": _is_project_manager_user(project_doc),
	}


@frappe.whitelist()
def create_task(
	subject: str,
	project: str,
	parent_task: str | None = None,
	priority: str = "Medium",
	status: str = "Open",
	exp_end_date: str | None = None,
	milestone: str | None = None,
	assign: str | None = None,
):
	"""Create a new task."""
	require_project_hub_access()
	if not subject or not project:
		frappe.throw(_("Subject and Project are required"))

	if parent_task:
		status = "Open"

	if milestone:
		milestone_doc = frappe.get_doc("Project Milestone", milestone)
		if milestone_doc.project != project:
			frappe.throw(_("Milestone does not belong to the selected project"))

	# If parent_task is provided, ensure it's a group task
	parent = None
	if parent_task:
		parent = frappe.get_doc("Task", parent_task)
		if parent.status in ("Completed", "Cancelled"):
			frappe.throw(
				_("Cannot add a subtask to {0} because it is {1}").format(
					frappe.bold(parent.subject), _(parent.status)
				)
			)
		if not parent.is_group:
			# Automatically make it a group
			parent.is_group = 1
			parent.save()

	# Calculate idx (position in list)
	existing_tasks = frappe.get_all(
		"Task",
		filters={"project": project, "parent_task": parent_task or ["is", "not set"]},
		fields=["idx"],
		order_by="idx desc",
		limit=1,
	)
	new_idx = (existing_tasks[0]["idx"] + 1) if existing_tasks else 0

	task = frappe.get_doc(
		{
			"doctype": "Task",
			"subject": subject,
			"project": project,
			"parent_task": parent_task,
			"priority": priority,
			"status": status,
			"exp_end_date": exp_end_date,
			"milestone": milestone,
			"idx": new_idx,
		}
	)
	task.insert()

	if assign:
		from frappe.desk.form.assign_to import add as add_assignment

		add_assignment({"doctype": "Task", "name": task.name, "assign_to": [assign]})

	return {
		"name": task.name,
		"subject": task.subject,
		"project": task.project,
		"status": task.status,
		"priority": task.priority,
		"parent_task": task.parent_task,
		"is_group": task.is_group,
		"exp_start_date": task.exp_start_date,
		"exp_end_date": task.exp_end_date,
		"progress": task.progress,
		"milestone": task.get("milestone"),
		"_assign": frappe.as_json([assign]) if assign else task.get("_assign"),
		"idx": task.idx,
	}


@frappe.whitelist()
def update_task(task_name: str, **kwargs):
	"""Update task fields."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)
	if kwargs.get("status") == "Completed" and kwargs.get("completed_by"):
		task.completed_by = kwargs["completed_by"]

	# Check if trying to set status to Completed
	if kwargs.get("status") == "Completed":
		incomplete_subtasks = _get_incomplete_subtasks(task_name)
		if incomplete_subtasks:
			subtask_names = ", ".join([s["subject"] for s in incomplete_subtasks[:3]])
			if len(incomplete_subtasks) > 3:
				subtask_names += " " + _("and {0} more").format(len(incomplete_subtasks) - 3)

			# Show as info message instead of error
			frappe.msgprint(
				_("Cannot complete task. {0} subtask(s) are not completed: {1}").format(
					len(incomplete_subtasks), subtask_names
				),
				title=_("Complete Subtasks First"),
				indicator="blue",
			)
			# Return current task state without changes
			return {
				"name": task.name,
				"subject": task.subject,
				"status": task.status,
				"priority": task.priority,
				"parent_task": task.parent_task,
				"is_group": task.is_group,
				"exp_start_date": task.exp_start_date,
				"exp_end_date": task.exp_end_date,
				"progress": task.progress,
				"description": task.description,
				"reference_link": getattr(task, "reference_link", None),
				"is_blocked": task.get("is_blocked"),
				"is_overdue": compute_is_overdue(task),
			}

	# Allowed fields to update
	allowed_fields = [
		"subject",
		"status",
		"priority",
		"exp_start_date",
		"exp_end_date",
		"progress",
		"description",
		"reference_link",
		"is_group",
		"project",
		"expected_time",
		"is_blocked",
	]

	for field in allowed_fields:
		if field not in kwargs:
			continue
		value = kwargs[field]
		if field == "is_blocked":
			value = cint(value)
		task.set(field, value)

	# Set completed_on date when task is completed, clear it otherwise
	if kwargs.get("status") == "Completed":
		task.completed_on = today()
	elif "status" in kwargs and kwargs["status"] != "Completed":
		task.completed_on = None

	task.save()

	return {
		"name": task.name,
		"subject": task.subject,
		"status": task.status,
		"priority": task.priority,
		"parent_task": task.parent_task,
		"is_group": task.is_group,
		"exp_start_date": task.exp_start_date,
		"exp_end_date": task.exp_end_date,
		"progress": task.progress,
		"description": task.description,
		"reference_link": getattr(task, "reference_link", None),
		"project": task.project,
		"expected_time": getattr(task, "expected_time", None),
		"completed_on": task.completed_on,
		"completed_by": task.completed_by,
		"completed_by_name": (
			frappe.db.get_value("User", task.completed_by, "full_name") if task.completed_by else None
		),
		"is_blocked": task.get("is_blocked"),
		"is_overdue": compute_is_overdue(task),
	}


@frappe.whitelist()
def bulk_update_task_fields(task_names: list[str] | str, updates: dict | str):
	"""Update common fields on multiple tasks in one transaction."""
	require_project_hub_access()

	task_names = frappe.parse_json(task_names) if isinstance(task_names, str) else task_names
	updates = frappe.parse_json(updates) if isinstance(updates, str) else updates
	if not isinstance(task_names, list) or not task_names:
		frappe.throw(_("At least one task is required"))
	if not isinstance(updates, dict):
		frappe.throw(_("Task updates must be an object"))

	task_names = list(dict.fromkeys(task_names))
	if len(task_names) > 200:
		frappe.throw(_("You can update up to 200 tasks at a time"))

	allowed_fields = {"priority", "status", "exp_end_date", "expected_time"}
	field_updates = {key: value for key, value in updates.items() if key in allowed_fields}
	assignment_action = updates.get("assignment_action")
	assignee = updates.get("assignee")
	completed_by_by_task = updates.get("completed_by_by_task", {})
	if not isinstance(completed_by_by_task, dict):
		frappe.throw(_("Completion attribution must be an object"))
	if not field_updates and assignment_action not in ("set", "clear"):
		frappe.throw(_("Select at least one change"))
	if assignment_action == "set" and not assignee:
		frappe.throw(_("Select a user to assign"))

	if assignment_action == "set":
		user_doc = frappe.get_value("User", assignee, ["enabled", "user_type"])
		if not user_doc:
			frappe.throw(_("User {0} does not exist").format(assignee))
		if not user_doc[0]:
			frappe.throw(_("User {0} is disabled").format(assignee))
		if user_doc[1] != "System User":
			frappe.throw(_("Only System Users can be assigned to tasks"))
		if not frappe.db.exists(
			"Has Role", {"parent": assignee, "role": PROJEKT_HUB_ROLE, "parenttype": "User"}
		):
			frappe.throw(_("Only users with the {0} role can be assigned to tasks").format(PROJEKT_HUB_ROLE))

	tasks = []
	for task_name in task_names:
		task = frappe.get_doc("Task", task_name)
		task.check_permission("write")
		if field_updates.get("status") == "Completed":
			incomplete = _get_incomplete_subtasks(task.name)
			if incomplete:
				frappe.throw(
					_("Task {0} cannot be completed while it has incomplete subtasks").format(task.subject)
				)
		for field, value in field_updates.items():
			task.set(field, value)
		if field_updates.get("status") == "Completed":
			task.completed_on = today()
			if completed_by_by_task.get(task.name):
				task.completed_by = completed_by_by_task[task.name]
		elif "status" in field_updates:
			task.completed_on = None
		tasks.append(task)

	for task in tasks:
		task.save()

	if assignment_action:
		for task in tasks:
			assign_task(task.name, action="clear")
			if assignment_action == "set":
				assign_task(task.name, user=assignee, action="add")

	return {"updated": len(tasks), "task_names": [task.name for task in tasks]}


@frappe.whitelist()
def get_all_projects():
	"""
	Get list of all active projects for task project change dropdown.
	Returns only non-cancelled and non-template projects.
	"""
	require_project_hub_access()
	projects = frappe.get_all(
		"Project",
		filters={"status": ["not in", ["Cancelled", "Template"]]},
		fields=["name", "project_name", "status"],
		order_by="project_name asc",
	)
	return projects


@frappe.whitelist()
def delete_task(task_name: str):
	"""Delete a task and optionally its children."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	# Check for children
	children = frappe.get_all("Task", filters={"parent_task": task_name})

	if children:
		# Delete children first (recursive)
		for child in children:
			delete_task(child["name"])

	# Clear links that would otherwise prevent deletion, while retaining the old
	# parent for the hierarchy roll-up below.
	old_parent = frappe.db.get_value("Task", task_name, "parent_task")
	frappe.db.set_value("Task", task_name, "parent_task", None, update_modified=False)
	frappe.db.delete("Task Depends On", {"task": task_name})
	frappe.db.sql("UPDATE `tabTimesheet Detail` SET task = NULL WHERE task = %s", task_name)
	frappe.delete_doc("Task", task_name)

	# The parent link was cleared before deletion so on_task_trash couldn't see it -
	# roll up progress to the real old parent here instead.
	if old_parent:
		_walk_ancestors(old_parent, reopen=False)

	return {"success": True}


@frappe.whitelist()
def reorder_task(
	task_name: str,
	parent_task: str | None = None,
	idx: int = 0,
):
	"""
	Reorder a task - change its parent and/or position.
	This handles both reparenting and reordering within the same parent.
	"""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)
	old_parent = task.parent_task

	# If changing parent
	if parent_task != old_parent:
		# If new parent exists, ensure it's a group
		if parent_task:
			# Recursion check is disabled on save below, so guard against cycles here
			ancestor = parent_task
			visited = set()
			while ancestor and ancestor not in visited:
				if ancestor == task_name:
					frappe.throw(_("A task cannot be moved under itself or its own subtask"))
				visited.add(ancestor)
				ancestor = frappe.db.get_value("Task", ancestor, "parent_task")

			new_parent = frappe.get_doc("Task", parent_task)
			if new_parent.status in ("Completed", "Cancelled"):
				frappe.throw(
					_("Cannot move a subtask under {0} because it is {1}").format(
						frappe.bold(new_parent.subject), _(new_parent.status)
					)
				)
			if not new_parent.is_group:
				new_parent.is_group = 1
				new_parent.save()

		task.parent_task = parent_task

	# Calculate the target among siblings after removing the dragged task. This
	# keeps a downward move in the same parent from being shifted by one row.
	siblings = frappe.get_all(
		"Task",
		filters={
			"project": task.project,
			"parent_task": parent_task or ["is", "not set"],
			"name": ["!=", task_name],
		},
		fields=["name", "idx"],
		order_by="idx, creation",
	)
	target_idx = max(0, min(int(idx), len(siblings)))
	task.idx = target_idx
	task.flags.ignore_recursion_check = True
	task.save()

	# Reindex siblings to maintain order
	for i, sibling in enumerate(siblings):
		new_idx = i if i < target_idx else i + 1
		if sibling["idx"] != new_idx:
			frappe.db.set_value("Task", sibling["name"], "idx", new_idx)

	return {"success": True}


@frappe.whitelist()
def toggle_task_status(task_name: str):
	"""Toggle task between Open and Completed."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)

	if task.status == "Completed":
		task.status = "Open"
		task.progress = 0
	else:
		# Check for incomplete subtasks before completing
		incomplete_subtasks = _get_incomplete_subtasks(task_name)
		if incomplete_subtasks:
			subtask_names = ", ".join([s["subject"] for s in incomplete_subtasks[:3]])
			if len(incomplete_subtasks) > 3:
				subtask_names += " " + _("and {0} more").format(len(incomplete_subtasks) - 3)

			# Show as info message instead of error
			frappe.msgprint(
				_("Cannot complete task. {0} subtask(s) are not completed: {1}").format(
					len(incomplete_subtasks), subtask_names
				),
				title=_("Complete Subtasks First"),
				indicator="blue",
			)
			# Return current task state without changes
			return {
				"name": task.name,
				"status": task.status,
				"progress": task.progress,
			}
		task.status = "Completed"
		task.progress = 100

	task.save()

	return {
		"name": task.name,
		"status": task.status,
		"progress": task.progress,
	}


@frappe.whitelist()
def bulk_update_tasks(tasks: list):
	"""
	Bulk update multiple tasks at once.
	Useful for drag & drop reordering.
	"""
	require_project_hub_access()
	if not tasks:
		return {"success": True}

	if isinstance(tasks, str):
		import json

		tasks = json.loads(tasks)

	for task_data in tasks:
		task_name = task_data.get("name")
		if not task_name:
			continue

		frappe.db.set_value(
			"Task",
			task_name,
			{
				"parent_task": task_data.get("parent_task"),
				"idx": task_data.get("idx", 0),
			},
		)

	return {"success": True}


@frappe.whitelist()
def get_users():
	"""Get list of users that can be assigned to tasks and projects.

	Only enabled System Users holding the "Projekt HUB User" role are returned.
	"""
	require_project_hub_access()
	hub_user_names = get_projekt_hub_user_names()
	if not hub_user_names:
		return []

	return frappe.get_all(
		"User",
		filters={
			"enabled": 1,
			"user_type": "System User",
			"name": ["in", hub_user_names],
		},
		fields=["name", "full_name", "user_image"],
		order_by="full_name",
	)


@frappe.whitelist()
def get_task_completion_assignees(task_name: str):
	"""Return active assignees that can be attributed when a task is completed.

	Also called by the Desk Task form (public/js/task_completion.js), which any
	Task editor uses, so access follows the Task's own read permission rather
	than the Projekt HUB role.
	"""
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)
	task.check_permission("read")
	assigned_users = frappe.get_all(
		"ToDo",
		filters={
			"reference_type": "Task",
			"reference_name": task_name,
			"status": "Open",
			"allocated_to": ["is", "set"],
		},
		pluck="allocated_to",
	)
	assigned_users = sorted(set(assigned_users))
	if not assigned_users:
		return []

	users = frappe.get_all(
		"User",
		filters={"name": ["in", assigned_users]},
		fields=["name", "full_name"],
	)
	user_names = {user.name: user.full_name for user in users}
	return [{"user": user, "full_name": user_names.get(user) or user} for user in assigned_users]


@frappe.whitelist()
def assign_task(
	task_name: str,
	user: str | None = None,
	action: str = "add",
):
	"""Assign or unassign a user to/from a task."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	from frappe.desk.form.assign_to import add as add_assignment
	from frappe.desk.form.assign_to import remove as remove_assignment

	if action == "add" and user:
		# Validate user exists, is enabled, and is a System User
		user_doc = frappe.get_value("User", user, ["enabled", "user_type"])
		if not user_doc:
			frappe.throw(_("User {0} does not exist").format(user))

		enabled, user_type = user_doc
		if not enabled:
			frappe.throw(_("User {0} is disabled").format(user))

		if user_type != "System User":
			frappe.throw(_("Only System Users can be assigned to tasks"))

		if not frappe.db.exists("Has Role", {"parent": user, "role": PROJEKT_HUB_ROLE, "parenttype": "User"}):
			frappe.throw(_("Only users with the {0} role can be assigned to tasks").format(PROJEKT_HUB_ROLE))

		add_assignment(
			{
				"doctype": "Task",
				"name": task_name,
				"assign_to": [user],
			}
		)

		# Auto-assign user to project if not already assigned
		task = frappe.get_doc("Task", task_name)
		if task.project:
			# Check if user is already assigned to the project
			existing = frappe.db.exists("Project User", {"parent": task.project, "user": user})

			if not existing:
				# Add user to project
				try:
					project_user = frappe.get_doc(
						{
							"doctype": "Project User",
							"parent": task.project,
							"parenttype": "Project",
							"parentfield": "users",
							"user": user,
						}
					)
					project_user.insert(ignore_permissions=True)
				except Exception as e:
					frappe.log_error(f"Failed to auto-assign user {user} to project {task.project}: {e!s}")

	elif action == "remove" and user:
		remove_assignment("Task", task_name, user)
	elif action == "clear":
		# Remove all assignments
		assignments = frappe.get_all(
			"ToDo",
			filters={
				"reference_type": "Task",
				"reference_name": task_name,
				"status": "Open",
			},
			pluck="allocated_to",
		)
		for assigned_user in assignments:
			remove_assignment("Task", task_name, assigned_user)

	# Get updated task with _assign
	task = frappe.get_doc("Task", task_name)

	return {
		"name": task.name,
		"_assign": task._assign,
	}


@frappe.whitelist()
def get_project_users(project: str):
	"""Get users assigned to a project."""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	project_doc = frappe.get_doc("Project", project)

	users = []
	for user in project_doc.users:
		user_doc = frappe.get_doc("User", user.user)
		users.append(
			{
				"user": user.user,
				"full_name": user_doc.full_name,
				"user_image": user_doc.user_image,
			}
		)

	return users


@frappe.whitelist()
def add_project_user(project: str, user: str):
	"""Add a user to a project."""
	require_project_hub_access()
	if not project or not user:
		frappe.throw(_("Project and user are required"))

	# Check if user already exists
	existing = frappe.db.exists("Project User", {"parent": project, "user": user})

	if existing:
		return {"message": "User already in project"}

	# Insert directly into child table to avoid email notifications
	project_user = frappe.get_doc(
		{
			"doctype": "Project User",
			"parent": project,
			"parenttype": "Project",
			"parentfield": "users",
			"user": user,
		}
	)
	project_user.insert(ignore_permissions=True)

	return {"success": True}


@frappe.whitelist()
def remove_project_user(project: str, user: str):
	"""Remove a user from a project."""
	require_project_hub_access()
	if not project or not user:
		frappe.throw(_("Project and user are required"))

	# Delete directly from child table to avoid email notifications
	frappe.db.delete("Project User", {"parent": project, "user": user})

	return {"success": True}


@frappe.whitelist()
def get_task_timelogs(task_name: str):
	"""Get time logs for a task: all for the project's manager and admins, otherwise only the user's own."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	# Get timesheets that have time logs for this task
	timelogs = frappe.db.sql(
		"""
		SELECT
			ts.name as timesheet_name,
			ts.owner,
			ts.employee,
			ts.employee_name,
			ts.status,
			ts.docstatus,
			ts.workflow_state,
			ts.rejection_reason,
			tsd.name as timelog_name,
			tsd.activity_type,
			tsd.hours,
			tsd.is_billable,
			tsd.from_time,
			tsd.to_time,
			tsd.description,
			tsd.idx,
			ts.creation,
			ts.modified
		FROM `tabTimesheet Detail` tsd
		INNER JOIN `tabTimesheet` ts ON tsd.parent = ts.name
		WHERE tsd.task = %s
		ORDER BY tsd.from_time DESC
		""",
		task_name,
		as_dict=1,
	)

	session_user = frappe.session.user
	session_employee = get_employee_for_user(session_user)

	def is_own(log):
		return _is_own_record(log, session_user, session_employee)

	# Other people's hours are visible only to the manager named on the task's
	# project, and to Administrator / System Manager
	project = frappe.db.get_value("Task", task_name, "project")
	project_manager = frappe.db.get_value("Project", project, "project_manager") if project else None
	sees_all = (
		session_user == "Administrator"
		or bool({"Administrator", "System Manager"} & set(frappe.get_roles(session_user)))
		or bool(project_manager and project_manager == session_user)
	)
	if not sees_all:
		timelogs = [log for log in timelogs if is_own(log)]

	# Show the employee assigned on the timesheet, not whoever created it
	for log in timelogs:
		# Same rules as update_timelog: only own entries on a draft timesheet
		# that is not waiting for approval
		log["can_edit"] = 1 if _is_editable_timesheet_state(log) and is_own(log) else 0

		if log.employee:
			log["user_full_name"] = log.employee_name
			log["user_image"] = frappe.get_cached_value("Employee", log.employee, "image")
		else:
			user = frappe.get_cached_doc("User", log.owner)
			log["user_full_name"] = user.full_name
			log["user_image"] = user.user_image

	# Calculate total hours
	total_hours = sum(log.get("hours", 0) for log in timelogs)

	return {
		"timelogs": timelogs,
		"total_hours": total_hours,
	}


@frappe.whitelist()
def get_my_timelogs(
	start_date: str | None = None,
	end_date: str | None = None,
	status: str | None = None,
	project: str | None = None,
	activity_type: str | None = None,
	search: str | None = None,
):
	"""Get time logs for the current user with optional filters."""
	require_project_hub_access()
	user = frappe.session.user
	employee = get_employee_for_user(user)

	if employee:
		conditions = ["(ts.owner = %s OR ts.employee = %s)", "ts.docstatus < 2"]
		values: list[str] = [user, employee]
	else:
		conditions = ["ts.owner = %s", "ts.docstatus < 2"]
		values: list[str] = [user]

	if status:
		condition, status_values = _approval_status_condition(status)
		conditions.append(condition)
		values.extend(status_values)
	if project:
		conditions.append("tsd.project = %s")
		values.append(project)
	if activity_type:
		conditions.append("tsd.activity_type = %s")
		values.append(activity_type)
	if start_date:
		conditions.append("DATE(tsd.from_time) >= %s")
		values.append(start_date)
	if end_date:
		conditions.append("DATE(tsd.from_time) <= %s")
		values.append(end_date)
	if search:
		search_value = f"%{search}%"
		conditions.append(
			"(tsd.description LIKE %s OR tsd.task LIKE %s OR task.subject LIKE %s OR tsd.project LIKE %s)"
		)
		values.extend([search_value, search_value, search_value, search_value])

	condition_sql = " AND ".join(conditions)

	query = (
		"""
		SELECT
			ts.name as timesheet_name,
			ts.status,
			ts.docstatus,
			ts.workflow_state,
			ts.rejection_reason,
			ts.reviewed_by,
			reviewer.full_name as reviewed_by_name,
			ts.reviewed_on,
			ts.owner,
			ts.employee,
			ts.employee_name,
			tsd.name as timelog_name,
			tsd.activity_type,
			tsd.hours,
			tsd.is_billable,
			tsd.from_time,
			tsd.to_time,
			tsd.description,
			tsd.task,
			tsd.project,
			tsd.idx,
			ts.creation,
			ts.modified,
			task.subject as task_subject,
			proj.project_name as project_name
		FROM `tabTimesheet Detail` tsd
		INNER JOIN `tabTimesheet` ts ON tsd.parent = ts.name
		LEFT JOIN `tabTask` task ON tsd.task = task.name
		LEFT JOIN `tabProject` proj ON tsd.project = proj.name
		LEFT JOIN `tabUser` reviewer ON ts.reviewed_by = reviewer.name
		WHERE """
		+ condition_sql
		+ """
		ORDER BY tsd.from_time DESC, tsd.idx DESC
		"""
	)
	timelogs = frappe.db.sql(query, values, as_dict=1)

	return {"timelogs": timelogs, "total": len(timelogs)}


@frappe.whitelist()
def get_timesheets_to_approve(
	project: str | None = None,
	employee: str | None = None,
	start_date: str | None = None,
	end_date: str | None = None,
	search: str | None = None,
	limit: int | str = 200,
	state: str = "pending",
):
	"""Return the pending (or, with ``state="rejected"``, the rejected) timesheets the current user may decide on.

	``counts`` holds the size of both queues, unfiltered, for the tabs of the page.

	``projects`` and ``employees`` are the filter options of the whole queue. The
	filters then narrow it; ``total`` and ``total_hours`` count every match, ``items``
	holds at most ``limit`` of them.
	"""
	require_project_hub_access()
	if not timesheet_approval.can_review():
		return {"items": [], "total": 0, "total_hours": 0, "projects": [], "employees": [], "counts": {}}

	try:
		page_length = min(max(int(limit or 200), 1), 200)
	except (TypeError, ValueError):
		page_length = 200

	rejected_view = cstr(state).strip().lower() == "rejected"

	# Every timesheet of the state: who may review one is only known per document, so
	# paging before that check would hide older hours behind those of others.
	def decidable(workflow_state, order_by):
		names = frappe.get_list(
			"Timesheet",
			filters=[["workflow_state", "=", workflow_state], ["docstatus", "=", 0]],
			pluck="name",
			order_by=order_by,
			limit_page_length=0,
		)
		docs = (frappe.get_doc("Timesheet", name) for name in names)
		return [doc for doc in docs if timesheet_approval.may_decide(doc)]

	pending_order = "approval_requested_on desc, modified desc"
	rejected_order = "reviewed_on desc, modified desc"
	if rejected_view:
		docs = decidable(timesheet_approval.REJECTED, rejected_order)
		counts = {"rejected": len(docs), "pending": len(decidable(timesheet_approval.PENDING, pending_order))}
	else:
		docs = decidable(timesheet_approval.PENDING, pending_order)
		counts = {"pending": len(docs), "rejected": len(decidable(timesheet_approval.REJECTED, rejected_order))}

	labels = {}
	queue = [_approval_queue_item(doc, labels) for doc in docs]

	needle = cstr(search).strip().lower()
	items = [
		item
		for item in queue
		if (not project or project in {option["name"] for option in item["projects"]})
		and (not employee or item["employee"] == employee)
		and (not start_date or getdate(item["end_date"]) >= getdate(start_date))
		and (not end_date or getdate(item["start_date"]) <= getdate(end_date))
		and (not needle or needle in item["search_text"])
	]

	project_options = {option["name"]: option for item in queue for option in item["projects"]}
	employee_options = {
		item["employee"]: {"name": item["employee"], "label": item["employee_name"] or item["employee"]}
		for item in queue
		if item["employee"]
	}
	for item in queue:
		del item["search_text"]

	return {
		"items": items[:page_length],
		"total": len(items),
		"total_hours": sum(flt(item["total_hours"]) for item in items),
		"projects": list(project_options.values()),
		"employees": list(employee_options.values()),
		"has_more": len(items) > page_length,
		"counts": counts,
	}


def _approval_queue_item(doc, labels: dict) -> dict:
	"""A timesheet as the approval page shows it. ``labels`` caches project and task titles."""

	def label(doctype, name, fieldname):
		if not name:
			return None
		if (doctype, name) not in labels:
			labels[doctype, name] = frappe.db.get_value(doctype, name, fieldname)
		return labels[doctype, name]

	projects = {}
	entries = []
	search_parts = [doc.name, doc.employee_name, doc.employee, doc.parent_project]
	for time_log in doc.time_logs:
		project_name = time_log.project or doc.parent_project
		project_label = label("Project", project_name, "project_name")
		task_subject = label("Task", time_log.task, "subject")
		if project_name:
			projects[project_name] = {"name": project_name, "label": project_label or project_name}
		search_parts.extend([project_name, project_label, time_log.task, task_subject, time_log.description])
		entries.append(
			{
				"name": time_log.name,
				"task": time_log.task,
				"task_subject": task_subject or time_log.task,
				"project": project_name,
				"project_name": project_label or project_name,
				"activity_type": time_log.activity_type,
				"hours": time_log.hours,
				"from_time": time_log.from_time,
				"to_time": time_log.to_time,
				"description": time_log.description,
				"is_billable": time_log.is_billable,
			}
		)

	employee_name = doc.employee_name or frappe.utils.get_fullname(timesheet_approval.get_employee_user(doc))
	return {
		"name": doc.name,
		"employee": doc.employee,
		"employee_name": employee_name,
		"start_date": doc.start_date,
		"end_date": doc.end_date,
		"total_hours": doc.total_hours,
		"billable_hours": sum(flt(log.hours) for log in doc.time_logs if cint(log.is_billable)),
		"approval_requested_on": doc.approval_requested_on,
		"rejection_reason": doc.get("rejection_reason"),
		"reviewed_on": doc.get("reviewed_on"),
		"reviewed_by_name": frappe.utils.get_fullname(doc.reviewed_by) if doc.get("reviewed_by") else None,
		"projects": list(projects.values()),
		"entries": entries,
		"search_text": " ".join(cstr(part) for part in search_parts if part).lower(),
	}


@frappe.whitelist(methods=["POST"])
def approve_timesheet_for_project_manager(timesheet: str, billable: str | dict | None = None):
	"""Approve a pending timesheet for the assigned project manager.

	``billable`` (JSON, row name -> 0/1) sets whether each time entry is billable.
	"""
	require_project_hub_access()
	if not timesheet:
		frappe.throw(_("Timesheet is required"))

	if isinstance(billable, str):
		billable = frappe.parse_json(billable) if billable.strip() else None
	if billable is not None and not isinstance(billable, dict):
		frappe.throw(_("Invalid billable entries"))

	doc = timesheet_approval.approve_timesheet(timesheet, billable)
	return {"name": doc.name, "workflow_state": doc.workflow_state, "total_hours": doc.total_hours}


@frappe.whitelist(methods=["POST"])
def set_timesheet_billable(timesheet: str, billable: str | dict):
	"""Save which time entries of a pending timesheet are billable, without approving it.

	``billable`` (JSON, row name -> 0/1). Returns the resulting flags of every entry.
	"""
	require_project_hub_access()
	if not timesheet:
		frappe.throw(_("Timesheet is required"))

	if isinstance(billable, str):
		billable = frappe.parse_json(billable) if billable.strip() else None
	if not isinstance(billable, dict):
		frappe.throw(_("Invalid billable entries"))

	doc = timesheet_approval.set_billable(timesheet, billable)
	return {
		"name": doc.name,
		"billable_hours": sum(flt(log.hours) for log in doc.time_logs if cint(log.is_billable)),
		"entries": {log.name: cint(log.is_billable) for log in doc.time_logs},
	}


@frappe.whitelist()
def create_timelog(
	task: str,
	hours: float,
	activity_type: str | None = "Execution",
	description: str | None = None,
	from_time: str | None = None,
	to_time: str | None = None,
	is_billable: int | None = None,
):
	"""
	Create a time log entry for a task.
	Each entry is a new Timesheet of its own, so it can be approved or rejected alone.
	"""
	require_project_hub_access()
	if not task or not hours:
		frappe.throw(_("Task and hours are required"))

	# Validate hours
	try:
		hours = float(hours)
		if hours <= 0:
			frappe.throw(_("Hours must be greater than 0"))
	except ValueError:
		frappe.throw(_("Invalid hours value"))

	user = frappe.session.user
	today = frappe.utils.today()

	# Get task details
	task_doc = frappe.get_doc("Task", task)
	timelog_meta = frappe.get_meta("Timesheet Detail")

	timelog_row = {
		"activity_type": activity_type,
		"hours": hours,
		"from_time": from_time or frappe.utils.now(),
		"to_time": to_time or frappe.utils.now(),
		"description": description or "",
		"task": task,
		"project": task_doc.project,
	}
	if is_billable is not None and timelog_meta.has_field("is_billable"):
		timelog_row["is_billable"] = cint(is_billable)

	# Every time log gets its own Timesheet: approval submits a whole
	# Timesheet, so entries sharing one could only be approved or rejected
	# together.
	timesheet = frappe.get_doc(
		{
			"doctype": "Timesheet",
			"employee": get_employee_for_user(user),
			"parent_project": task_doc.project,
			"start_date": today,
			"end_date": today,
			"time_logs": [timelog_row],
		}
	)
	timesheet.insert()

	# Return the created log with user info
	latest_log = timesheet.time_logs[-1]

	# Get user details
	user_doc = frappe.get_cached_doc("User", user)

	return {
		"timesheet_name": timesheet.name,
		"timelog_name": latest_log.name,
		"activity_type": latest_log.activity_type,
		"hours": latest_log.hours,
		"is_billable": getattr(latest_log, "is_billable", 0),
		"from_time": latest_log.from_time,
		"to_time": latest_log.to_time,
		"description": latest_log.description,
		"task": latest_log.task,
		"project": latest_log.project,
		"status": timesheet.status,
		"owner": user,
		"user_full_name": user_doc.full_name,
		"user_image": user_doc.user_image,
	}


@frappe.whitelist()
def update_timelog(
	timelog_name: str,
	hours: float | None = None,
	activity_type: str | None = None,
	description: str | None = None,
	from_time: str | None = None,
	to_time: str | None = None,
	project: str | None = None,
	is_billable: int | None = None,
):
	"""Update an existing time log entry."""
	require_project_hub_access()
	if not timelog_name:
		frappe.throw(_("Timelog name is required"))

	# Edit the row held by the parent doc - changes on a separately loaded
	# Timesheet Detail would be discarded by timesheet.save()
	parent = frappe.db.get_value("Timesheet Detail", timelog_name, "parent")
	if not parent:
		frappe.throw(_("Time log {0} not found").format(timelog_name), frappe.DoesNotExistError)
	timesheet = frappe.get_doc("Timesheet", parent)
	timelog = next(d for d in timesheet.time_logs if d.name == timelog_name)

	if not _is_own_timesheet(timesheet):
		frappe.throw(_("You can only edit your own time logs"))

	# Validate timesheet state before update
	if timesheet.docstatus == 1:
		frappe.throw(_("Cannot update time logs from a submitted timesheet. Please cancel it first."))
	elif timesheet.docstatus == 2:
		frappe.throw(_("Cannot modify a cancelled timesheet"))
	_check_not_waiting_for_approval(timesheet)

	# Update fields
	if hours is not None:
		timelog.hours = float(hours)
	if activity_type:
		timelog.activity_type = activity_type
	if description is not None:
		timelog.description = description
	if from_time:
		timelog.from_time = from_time
	if to_time:
		timelog.to_time = to_time
	if project is not None:
		if project:
			if not frappe.db.exists("Project", project):
				frappe.throw(_("Project {0} does not exist").format(project))
			project_status = frappe.db.get_value("Project", project, "status")
			if project_status == "Cancelled":
				frappe.throw(_("Cannot assign to a cancelled project"))
		timelog.project = project
	if is_billable is not None and timelog.meta.has_field("is_billable"):
		timelog.is_billable = cint(is_billable)

	timesheet.save()

	return {
		"timelog_name": timelog.name,
		"hours": timelog.hours,
		"activity_type": timelog.activity_type,
		"description": timelog.description,
		"project": timelog.project,
		"is_billable": getattr(timelog, "is_billable", 0),
	}


@frappe.whitelist()
def delete_timelog(timelog_name: str):
	"""Delete a time log entry."""
	require_project_hub_access()
	if not timelog_name:
		frappe.throw(_("Timelog name is required"))

	# Get the timesheet detail
	timelog = frappe.get_doc("Timesheet Detail", timelog_name)
	timesheet = frappe.get_doc("Timesheet", timelog.parent)

	# Check if user owns this timesheet or has admin privileges
	is_admin_deletion = False
	if not _is_own_timesheet(timesheet):
		# Allow System Manager and Administrator roles to delete any time logs
		user_roles = frappe.get_roles(frappe.session.user)
		if "System Manager" not in user_roles and "Administrator" not in user_roles:
			frappe.throw(_("You can only delete your own time logs"))
		else:
			is_admin_deletion = True

	# Validate timesheet state before deletion
	if timesheet.docstatus == 1:
		frappe.throw(_("Cannot delete time logs from a submitted timesheet. Please cancel it first."))
	elif timesheet.docstatus == 2:
		frappe.throw(_("Cannot modify a cancelled timesheet"))
	_check_not_waiting_for_approval(timesheet)

	# Check for linked documents before attempting deletion
	linked_docs = frappe.get_all(
		"Dynamic Link",
		filters={"link_doctype": "Timesheet", "link_name": timesheet.name},
		fields=["parent", "parenttype"],
	)

	if linked_docs:
		doc_list = ", ".join([f"{doc['parenttype']}: {doc['parent']}" for doc in linked_docs])
		frappe.throw(_("Cannot delete timesheet. It is linked to: {0}").format(doc_list))

	# Reload to prevent race condition before checking
	timesheet.reload()

	# Find the time log to remove (after reload)
	row = None
	for d in timesheet.time_logs:
		if d.name == timelog_name:
			row = d
			break

	# If row is already gone, treat as success (idempotent)
	if not row:
		return {"success": True}

	# Check if this is the last time log before removing
	if len(timesheet.time_logs) == 1:
		# If this is the last time log, delete the entire timesheet
		frappe.delete_doc("Timesheet", timesheet.name)
	else:
		# Otherwise, just remove this time log and save
		timesheet.remove(row)
		timesheet.save()

	# Log administrative deletion for audit trail
	if is_admin_deletion:
		frappe.log_error(
			f"Admin User {frappe.session.user} deleted time log '{timelog_name}' from timesheet '{timesheet.name}' owned by '{timesheet.owner}'",
			"Administrative Timesheet Deletion",
		)

	return {"success": True}


def get_employee_for_user(user: str):
	"""Get employee linked to user, or None if not found."""
	employee = frappe.db.get_value("Employee", {"user_id": user}, "name")
	return employee


def _is_own_record(record, user: str, employee: str | None) -> bool:
	"""A timesheet (or a time log row carrying its employee/owner) belongs to the user
	when its employee is the user's Employee, or it has no employee and the user created it."""
	if employee and record.employee == employee:
		return True
	return bool(not record.employee and record.owner == user)


def _is_own_timesheet(timesheet) -> bool:
	user = frappe.session.user
	return _is_own_record(timesheet, user, get_employee_for_user(user))


def _is_editable_timesheet_state(timesheet) -> bool:
	"""Hours can change on a draft timesheet unless it waits for approval."""
	if timesheet.get("docstatus") != 0:
		return False
	return (
		timesheet.get("workflow_state") != timesheet_approval.PENDING or not timesheet_approval.is_enabled()
	)


def _check_not_waiting_for_approval(timesheet):
	if timesheet.get("workflow_state") == timesheet_approval.PENDING and timesheet_approval.is_enabled():
		frappe.throw(
			_(
				"This time entry is waiting for approval and cannot be changed. "
				"To correct it, withdraw its timesheet from approval and send it again."
			),
			title=_("Waiting for approval"),
		)


# My Time status filter: approval stages on top of the billing statuses of
# Timesheet.status. "To Send" is everything the employee still has to send.
APPROVAL_STATUS_FILTERS = {
	"To Send": (
		"ts.docstatus = 0 AND COALESCE(ts.workflow_state, '') IN ('', %s, %s)",
		["Draft", "Rejected"],
	),
	"Draft": ("ts.docstatus = 0 AND COALESCE(ts.workflow_state, '') IN ('', %s)", ["Draft"]),
	"Pending Approval": ("ts.docstatus = 0 AND ts.workflow_state = %s", ["Pending Approval"]),
	"Rejected": ("ts.docstatus = 0 AND ts.workflow_state = %s", ["Rejected"]),
	"Approved": ("ts.docstatus = 1", []),
}


def _approval_status_condition(status: str) -> tuple[str, list]:
	if status in APPROVAL_STATUS_FILTERS:
		condition, values = APPROVAL_STATUS_FILTERS[status]
		return condition, list(values)
	return "ts.status = %s", [status]


@frappe.whitelist(methods=["POST"])
def send_timesheets_for_approval(timesheets: str | list[str]):
	"""Send the current user's draft and rejected timesheets for approval.

	Each timesheet is sent on its own: one that fails (e.g. overlapping hours) is
	reported back and does not stop the others.
	"""
	result = _apply_to_own_timesheets(
		timesheets,
		{
			timesheet_approval.DRAFT: timesheet_approval.SEND_FOR_APPROVAL,
			timesheet_approval.REJECTED: timesheet_approval.RESUBMIT,
		},
	)
	return {"sent": result["done"], "failed": result["failed"]}


@frappe.whitelist(methods=["POST"])
def send_timelog_for_approval(timelog_name: str):
	"""Send one time log for approval, separating it from a shared timesheet first."""
	require_project_hub_access()
	if not timelog_name:
		frappe.throw(_("Time log is required"))

	parent = frappe.db.get_value("Timesheet Detail", timelog_name, "parent")
	if not parent:
		frappe.throw(_("Time log {0} not found").format(timelog_name), frappe.DoesNotExistError)

	timesheet = frappe.get_doc("Timesheet", parent)
	if not _is_own_timesheet(timesheet):
		frappe.throw(_("You can only send your own time logs for approval"))
	if timesheet.docstatus != 0:
		frappe.throw(_("This time log is already submitted or cancelled"))
	if timesheet.workflow_state not in (timesheet_approval.DRAFT, timesheet_approval.REJECTED):
		frappe.throw(_("This time log is not ready to be sent for approval"))

	if len(timesheet.time_logs) > 1:
		timesheet = _split_timelog(timesheet, timelog_name)

	from frappe.model.workflow import apply_workflow

	action = (
		timesheet_approval.RESUBMIT
		if timesheet.workflow_state == timesheet_approval.REJECTED
		else timesheet_approval.SEND_FOR_APPROVAL
	)
	apply_workflow(timesheet, action)
	return {"sent": [timesheet.name], "timelog": timelog_name}


def _split_timelog(timesheet, timelog_name):
	"""Move one draft/rejected row into its own Timesheet, keeping its name."""
	row = next((row for row in timesheet.time_logs if row.name == timelog_name), None)
	if not row:
		frappe.throw(_("Time log {0} not found in its Timesheet").format(timelog_name))

	new_timesheet = frappe.new_doc("Timesheet")
	for fieldname in (
		"naming_series",
		"employee",
		"company",
		"customer",
		"currency",
		"exchange_rate",
		"parent_project",
		"department",
		"note",
	):
		if new_timesheet.meta.has_field(fieldname):
			new_timesheet.set(fieldname, timesheet.get(fieldname))

	row_data = row.as_dict()
	for fieldname in ("parent", "parenttype", "parentfield", "idx", "docstatus"):
		row_data.pop(fieldname, None)
	new_timesheet.append("time_logs", row_data)

	# Remove the row before inserting its copy: while the original is stored, ERPNext's
	# overlap check rejects the copy. A failed insert rolls the removal back with the
	# request.
	timesheet.remove(row)
	timesheet.save()
	# The row keeps its name, so the time log id the caller holds stays valid.
	new_timesheet.insert(set_child_names=False)
	return new_timesheet


@frappe.whitelist(methods=["POST"])
def withdraw_timesheets_from_approval(timesheets: str | list[str]):
	"""Take the current user's timesheets back from approval to draft, before anyone reviews them."""
	result = _apply_to_own_timesheets(timesheets, {timesheet_approval.PENDING: timesheet_approval.WITHDRAW})
	return {"withdrawn": result["done"], "failed": result["failed"]}


def _apply_to_own_timesheets(timesheets, action_by_state: dict[str, str]) -> dict:
	"""Apply the workflow action matching each timesheet's state, one timesheet at a time."""
	require_project_hub_access()
	names = frappe.parse_json(timesheets) if isinstance(timesheets, str) else timesheets
	if not isinstance(names, list) or not names:
		frappe.throw(_("Choose the timesheets"))
	if not timesheet_approval.is_enabled():
		frappe.throw(_("Timesheet approval is not set up on this site"))

	from frappe.model.workflow import apply_workflow

	done, failed = [], []
	for name in dict.fromkeys(names):
		savepoint = f"timesheet_approval_{len(done) + len(failed)}"
		frappe.db.savepoint(savepoint)
		try:
			timesheet = frappe.get_doc("Timesheet", name)
			if not _is_own_timesheet(timesheet):
				frappe.throw(_("You can only send or withdraw your own timesheets"))
			action = action_by_state.get(timesheet.workflow_state) if timesheet.docstatus == 0 else None
			if not action:
				frappe.throw(_("Timesheet {0} is already {1}").format(name, _(timesheet.workflow_state)))
			apply_workflow(timesheet, action)
			done.append(name)
		except (frappe.ValidationError, frappe.PermissionError) as error:
			frappe.db.rollback(save_point=savepoint)
			failed.append({"timesheet": name, "message": frappe.utils.strip_html(cstr(error))})

	# Failures are returned to the caller, not shown as one popup per timesheet.
	frappe.clear_messages()
	return {"done": done, "failed": failed}


@frappe.whitelist()
def get_activity_types():
	"""Get list of activity types from ERPNext."""
	require_project_hub_access()
	activity_types = frappe.get_all(
		"Activity Type",
		filters={"disabled": 0},
		fields=["name", "activity_type"],
		order_by="name",
	)
	# Return just the names as a list
	return [at.get("activity_type") or at.get("name") for at in activity_types]


@frappe.whitelist()
def get_quick_time_log_descriptions():
	"""Get list of predefined quick descriptions for time logs.

	Each entry carries its optional activity_type so the frontend can show a
	different set of chips per selected Activity Type; entries with no
	activity_type are shown regardless of the selected type.
	"""
	require_project_hub_access()
	return frappe.get_all(
		"Quick Time Log Description",
		filters={"disabled": 0},
		fields=["description", "activity_type"],
		order_by="sort_order asc, description asc",
	)


# Statuses people may not pick in the Hub. A missed due date is shown by the
# is_overdue flag instead, so the task keeps its real status (see overrides/task.py).
HIDDEN_TASK_STATUSES = ("Overdue",)


@frappe.whitelist()
def get_task_statuses():
	"""Get list of task statuses from ERPNext."""
	require_project_hub_access()
	# Get status options from Task doctype meta
	task_meta = frappe.get_meta("Task")
	status_field = task_meta.get_field("status")

	if status_field and status_field.options:
		# Options are stored as newline-separated string
		statuses = [s.strip() for s in status_field.options.split("\n") if s.strip()]
		return [s for s in statuses if s not in HIDDEN_TASK_STATUSES]

	# Fallback to default statuses
	return ["Open", "Working", "Pending Review", "Completed", "Cancelled"]


@frappe.whitelist()
def get_task_priorities():
	"""Get list of task priorities from ERPNext."""
	require_project_hub_access()
	# Get priority options from Task doctype meta
	task_meta = frappe.get_meta("Task")
	priority_field = task_meta.get_field("priority")

	if priority_field and priority_field.options:
		# Options are stored as newline-separated string
		priorities = [p.strip() for p in priority_field.options.split("\n") if p.strip()]
		return priorities

	# Fallback to default priorities
	return ["Low", "Medium", "High", "Urgent"]


# =============================================================================
# MILESTONE API
# =============================================================================


@frappe.whitelist()
def get_project_milestones(project: str):
	"""
	Get all milestones for a project with calculated progress and health status.
	Milestones are always scoped to a single project.
	"""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	milestones = frappe.get_all(
		"Project Milestone",
		filters={"project": project},
		fields=[
			"name",
			"milestone_name",
			"description",
			"milestone_date",
			"status",
			"priority",
			"color",
			"sort_order",
			"progress",
			"total_tasks",
			"completed_tasks",
		],
		order_by="sort_order asc, milestone_date asc, creation asc",
	)

	for milestone in milestones:
		if not milestone.get("milestone_name"):
			milestone["milestone_name"] = milestone.get("name")
		# Calculate health status
		milestone["health"] = _calculate_milestone_health(milestone)

	return milestones


def _calculate_milestone_health(milestone):
	"""Calculate health status based on deadline and progress."""
	if milestone.get("status") == "Completed":
		return "completed"

	if milestone.get("status") == "Cancelled":
		return "cancelled"

	if not milestone.get("milestone_date"):
		return "no_deadline"

	from frappe.utils import date_diff, getdate, today

	deadline = getdate(milestone["milestone_date"])
	today_date = getdate(today())

	if deadline < today_date:
		return "overdue"

	days_remaining = date_diff(deadline, today_date)
	progress = milestone.get("progress", 0)

	# At risk if less than 7 days and less than 70% done
	if days_remaining <= 7 and progress < 70:
		return "at_risk"

	# At risk if less than 14 days and less than 50% done
	if days_remaining <= 14 and progress < 50:
		return "at_risk"

	return "on_track"


@frappe.whitelist()
def create_milestone(
	project: str,
	milestone_name: str,
	description: str | None = None,
	milestone_date: str | None = None,
	priority: str = "Medium",
	color: str | None = None,
):
	"""
	Create a new milestone for a project.
	Milestone is always linked to exactly one project.
	"""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	if not milestone_name:
		frappe.throw(_("Milestone name is required"))

	# Verify project exists
	if not frappe.db.exists("Project", project):
		frappe.throw(_("Project {0} does not exist").format(project))

	milestone = frappe.get_doc(
		{
			"doctype": "Project Milestone",
			"project": project,
			"milestone_name": milestone_name,
			"description": description,
			"milestone_date": milestone_date,
			"priority": priority,
			"color": color,
			"status": "Open",
			"sort_order": (
				frappe.db.sql(
					"SELECT COALESCE(MAX(sort_order), 0) FROM `tabProject Milestone` WHERE project = %s",
					(project,),
				)[0][0]
				or 0
			)
			+ 1,
		}
	)

	milestone.insert()

	return {
		"name": milestone.name,
		"milestone_name": milestone.milestone_name,
		"project": milestone.project,
		"description": milestone.description,
		"milestone_date": milestone.milestone_date,
		"status": milestone.status,
		"priority": milestone.priority,
		"color": milestone.color,
		"sort_order": milestone.sort_order,
		"progress": milestone.progress,
		"total_tasks": milestone.total_tasks,
		"completed_tasks": milestone.completed_tasks,
		"health": "on_track",
	}


@frappe.whitelist()
def update_milestone(
	milestone_name: str,
	new_milestone_name: str | None = None,
	description: str | None = None,
	milestone_date: str | None = None,
	status: str | None = None,
	priority: str | None = None,
	color: str | None = None,
):
	"""
	Update milestone details.
	Project cannot be changed - milestone is always bound to its original project.
	"""
	require_project_hub_access()
	if not milestone_name:
		frappe.throw(_("Milestone name is required"))

	milestone = frappe.get_doc("Project Milestone", milestone_name)

	# Update allowed fields
	if new_milestone_name is not None:
		milestone.milestone_name = new_milestone_name

	if description is not None:
		milestone.description = description

	if milestone_date is not None:
		milestone.milestone_date = milestone_date

	if status is not None:
		milestone.status = status

	if priority is not None:
		milestone.priority = priority

	if color is not None:
		milestone.color = color

	milestone.save()

	return {
		"name": milestone.name,
		"milestone_name": milestone.milestone_name,
		"project": milestone.project,
		"description": milestone.description,
		"milestone_date": milestone.milestone_date,
		"status": milestone.status,
		"priority": milestone.priority,
		"color": milestone.color,
		"sort_order": milestone.sort_order,
		"progress": milestone.progress,
		"total_tasks": milestone.total_tasks,
		"completed_tasks": milestone.completed_tasks,
		"health": _calculate_milestone_health(milestone.as_dict()),
	}


@frappe.whitelist()
def reorder_project_milestones(project: str, milestone_names: str):
	"""Persist manual milestone order for a single project."""
	require_project_hub_access()
	if not project:
		frappe.throw(_("Project is required"))

	if not milestone_names:
		frappe.throw(_("Milestone order is required"))

	# Permission check: user must have write access to the project
	if not frappe.has_permission("Project", "write", doc=project):
		frappe.throw(_("You do not have permission to reorder milestones for this project"))

	if isinstance(milestone_names, str):
		milestone_names = frappe.parse_json(milestone_names)

	if not isinstance(milestone_names, list):
		frappe.throw(_("Milestone order must be a list"))

	project_milestones = set(
		frappe.get_all(
			"Project Milestone",
			filters={"project": project},
			pluck="name",
		)
	)

	for milestone_name in milestone_names:
		if milestone_name not in project_milestones:
			frappe.throw(_("Milestone {0} does not belong to project {1}").format(milestone_name, project))

	for sort_order, milestone_name in enumerate(milestone_names):
		frappe.db.set_value(
			"Project Milestone", milestone_name, "sort_order", sort_order, update_modified=False
		)

	return {"success": True}


@frappe.whitelist()
def delete_milestone(milestone_name: str):
	"""
	Delete a milestone.
	All tasks linked to this milestone will have their milestone field cleared.
	"""
	require_project_hub_access()
	if not milestone_name:
		frappe.throw(_("Milestone name is required"))

	if not frappe.db.exists("Project Milestone", milestone_name):
		frappe.throw(_("Milestone {0} does not exist").format(milestone_name))

	# Unlink all tasks (handled by on_trash hook in doctype)
	frappe.delete_doc("Project Milestone", milestone_name)

	return {"success": True, "message": _("Milestone deleted successfully")}


@frappe.whitelist()
def assign_task_to_milestone(task_name: str, milestone: str | None = None):
	"""
	Assign a task to a milestone or remove milestone assignment.
	Also assigns all subtasks to the same milestone.

	Args:
		task_name: Name of the task to update
		milestone: Name of the milestone to assign, or None/empty to remove assignment

	Validates that task and milestone belong to the same project.
	"""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)

	# If assigning to a milestone, validate same project
	if milestone:
		if not frappe.db.exists("Project Milestone", milestone):
			frappe.throw(_("Milestone {0} does not exist").format(milestone))

		milestone_project = frappe.db.get_value("Project Milestone", milestone, "project")

		if task.project != milestone_project:
			frappe.throw(
				_(
					"Task and milestone must belong to the same project. Task is in '{0}', milestone is in '{1}'"
				).format(task.project, milestone_project)
			)

	# Update task
	task.milestone = milestone if milestone else None
	task.save()

	# Also update all subtasks recursively
	subtasks_updated = _update_subtasks_milestone(task_name, milestone)

	# Progress updates are handled by doc_events hooks

	return {
		"success": True,
		"task": task_name,
		"milestone": task.milestone,
		"subtasks_updated": subtasks_updated,
		"message": _("Task and {0} subtasks milestone updated successfully").format(subtasks_updated),
	}


def _update_subtasks_milestone(parent_task: str, milestone: str) -> int:
	"""
	Recursively update milestone for all subtasks.
	Returns count of updated subtasks.
	"""
	subtasks = frappe.get_all("Task", filters={"parent_task": parent_task}, pluck="name")

	count = 0
	for subtask_name in subtasks:
		frappe.db.set_value("Task", subtask_name, "milestone", milestone, update_modified=True)
		count += 1
		# Recursively update children
		count += _update_subtasks_milestone(subtask_name, milestone)

	return count


@frappe.whitelist()
def get_milestone_tasks(milestone_name: str):
	"""
	Get all tasks assigned to a specific milestone.
	"""
	require_project_hub_access()
	if not milestone_name:
		frappe.throw(_("Milestone name is required"))

	if not frappe.db.exists("Project Milestone", milestone_name):
		frappe.throw(_("Milestone {0} does not exist").format(milestone_name))

	tasks = frappe.get_all(
		"Task",
		filters={"milestone": milestone_name},
		fields=[
			"name",
			"subject",
			"status",
			"priority",
			"exp_end_date",
			"progress",
			"_assign",
		],
		order_by="exp_end_date asc, creation asc",
	)

	return tasks


@frappe.whitelist()
def get_milestone_statuses():
	"""Get list of milestone statuses from the Project Milestone doctype."""
	require_project_hub_access()
	milestone_meta = frappe.get_meta("Project Milestone")
	status_field = milestone_meta.get_field("status")

	if status_field and status_field.options:
		# Options are stored as newline-separated string
		statuses = [s.strip() for s in status_field.options.split("\n") if s.strip()]
		if statuses:
			return statuses

	# Fallback to default statuses
	return ["Open", "In Progress", "Completed", "Cancelled"]


# =============================================================================
# MY TASKS API - Tasks assigned to current user across all projects
# =============================================================================


def _resolve_task_owner(user: str | None) -> str:
	"""Return whose tasks the My Tasks view lists.

	Everybody sees their own tasks; only managers may look at another user's.
	"""
	session_user = frappe.session.user
	if not user or user == session_user:
		return session_user
	if not can_plan_for_others():
		frappe.throw(_("You can only view your own tasks"), frappe.PermissionError)
	if user not in get_projekt_hub_user_names():
		frappe.throw(_("User {0} is not a Projekt HUB user").format(user), frappe.ValidationError)
	return user


@frappe.whitelist()
def get_task_viewer_context():
	"""Tell the My Tasks page whether the session user may browse other users' tasks."""
	require_project_hub_access()
	return {"user": frappe.session.user, "can_view_others": can_plan_for_others()}


@frappe.whitelist()
def get_my_tasks(
	status: str | None = None,
	priority: str | None = None,
	project: str | None = None,
	due_filter: str | None = None,
	search: str | None = None,
	sort_by: str = "default",
	sort_order: str = "asc",
	limit: int = 100,
	offset: int = 0,
	user: str | None = None,
):
	"""
	Get all tasks assigned to the current user across all projects.

	Managers (see access.can_plan_for_others) may pass ``user`` to list the tasks
	assigned to another Projekt HUB user instead.

	Args:
		status: Filter by status (comma-separated for multiple)
		priority: Filter by priority (comma-separated for multiple)
		project: Filter by project name
		due_filter: 'today', 'week', 'overdue', 'all'
		search: Search in subject
		sort_by: 'default', 'due_date', 'priority', 'modified', 'subject', 'project', 'status'
		sort_order: 'asc' or 'desc'
		limit: Number of results to return
		offset: Offset for pagination

	Returns:
		List of tasks with project info
	"""
	require_project_hub_access()
	user = _resolve_task_owner(user)

	# Build filters
	filters = []
	values = {"user": f'%"{user}"%'}

	# Base filter: assigned to current user
	filters.append("t._assign LIKE %(user)s")

	# Status filter
	if status:
		status_list = [s.strip() for s in status.split(",") if s.strip()]
		if status_list:
			status_placeholders = ", ".join([f"%(status_{i})s" for i in range(len(status_list))])
			filters.append(f"t.status IN ({status_placeholders})")
			for i, s in enumerate(status_list):
				values[f"status_{i}"] = s
	else:
		filters.append("t.status NOT IN ('Completed', 'Cancelled')")

	# Priority filter
	if priority:
		priority_list = [p.strip() for p in priority.split(",") if p.strip()]
		if priority_list:
			priority_placeholders = ", ".join([f"%(priority_{i})s" for i in range(len(priority_list))])
			filters.append(f"t.priority IN ({priority_placeholders})")
			for i, p in enumerate(priority_list):
				values[f"priority_{i}"] = p

	# Project filter
	if project:
		filters.append("t.project = %(project)s")
		values["project"] = project

	# Due date filter
	if due_filter:
		from frappe.utils import add_days, today

		today_date = today()

		if due_filter == "today":
			filters.append("t.exp_end_date = %(today)s")
			values["today"] = today_date
		elif due_filter == "week":
			week_end = add_days(today_date, 7)
			filters.append("t.exp_end_date BETWEEN %(today)s AND %(week_end)s")
			values["today"] = today_date
			values["week_end"] = week_end
		elif due_filter == "overdue":
			filters.append(
				"t.exp_end_date IS NOT NULL AND t.exp_end_date != '' AND t.exp_end_date < %(today)s "
				"AND t.status NOT IN ('Completed', 'Cancelled')"
			)
			values["today"] = today_date

	# Search filter
	if search:
		filters.append("t.subject LIKE %(search)s")
		values["search"] = f"%{search}%"

	# Build WHERE clause
	where_clause = " AND ".join(filters) if filters else "1=1"

	# Build ORDER BY clause
	# Note: MariaDB doesn't support NULLS LAST, use ISNULL() or COALESCE instead
	sort_direction = "DESC" if sort_order.lower() == "desc" else "ASC"

	if sort_by == "due_date":
		order_by = f"ISNULL(t.exp_end_date), t.exp_end_date {sort_direction}, t.modified DESC"
	elif sort_by == "priority":
		priority_order = "ASC" if sort_order.lower() == "asc" else "DESC"
		order_by = f"""
			CASE t.priority
				WHEN 'Urgent' THEN 1
				WHEN 'High' THEN 2
				WHEN 'Medium' THEN 3
				WHEN 'Low' THEN 4
				ELSE 5
			END {priority_order}, ISNULL(t.exp_end_date), t.exp_end_date ASC
		"""
	elif sort_by == "modified":
		order_by = f"t.modified {sort_direction}"
	elif sort_by == "subject":
		order_by = f"t.subject {sort_direction}, t.modified DESC"
	elif sort_by == "project":
		order_by = f"ISNULL(p.project_name), p.project_name {sort_direction}, t.modified DESC"
	elif sort_by == "status":
		order_by = f"t.status {sort_direction}, t.modified DESC"
	else:
		# Default: overdue first, then by due date, then by modified
		from frappe.utils import today

		values["sort_today"] = today()
		order_by = """
			CASE
				WHEN t.exp_end_date < %(sort_today)s AND t.status NOT IN ('Completed', 'Cancelled') THEN 0
				ELSE 1
			END ASC,
			ISNULL(t.exp_end_date), t.exp_end_date ASC,
			t.modified DESC
		"""

	# Execute query
	query = (
		"""
		SELECT
			t.name,
			t.subject,
			t.parent_task,
			parent.subject as parent_subject,
			t.status,
			t.priority,
			t.project,
			t.exp_start_date,
			t.exp_end_date,
			t.description,
			t.progress,
			t.expected_time,
			t.is_blocked,
			t._assign,
			t.completed_by,
			t.modified,
			t.creation,
			p.project_name,
			t.milestone,
			m.milestone_name,
			m.color AS milestone_color,
			(SELECT COUNT(*) FROM `tabTask` c WHERE c.parent_task = t.name) AS subtask_count,
			(
				SELECT COUNT(*) FROM `tabTask` c
				WHERE c.parent_task = t.name AND c.status = 'Completed'
			) AS subtask_done
		FROM `tabTask` t
		LEFT JOIN `tabTask` parent ON t.parent_task = parent.name
		LEFT JOIN `tabProject` p ON t.project = p.name
		LEFT JOIN `tabProject Milestone` m ON t.milestone = m.name
		WHERE """
		+ where_clause
		+ """
		ORDER BY """
		+ order_by
		+ """
		LIMIT %(limit)s OFFSET %(offset)s
	"""
	)
	tasks = frappe.db.sql(query, {**values, "limit": int(limit), "offset": int(offset)}, as_dict=True)

	# Get total count for pagination
	count_query = (
		"""
		SELECT COUNT(*) as count
		FROM `tabTask` t
		WHERE """
		+ where_clause
		+ """
	"""
	)
	total_count = frappe.db.sql(count_query, values, as_dict=True)[0].get("count", 0)

	for task in tasks:
		task["is_overdue"] = compute_is_overdue(task)

	return {
		"tasks": tasks,
		"total": total_count,
		"limit": limit,
		"offset": offset,
	}


@frappe.whitelist()
def get_my_tasks_projects(user: str | None = None):
	"""
	Get list of projects where current user (or, for managers, ``user``) has assigned tasks.
	Used for project filter dropdown.
	"""
	require_project_hub_access()
	user = _resolve_task_owner(user)

	projects = frappe.db.sql(
		"""
		SELECT DISTINCT
			p.name,
			p.project_name,
			p.status,
			COUNT(t.name) as task_count
		FROM `tabTask` t
		INNER JOIN `tabProject` p ON t.project = p.name
		WHERE t._assign LIKE %s
		AND t.status != 'Cancelled'
		AND p.status != 'Cancelled'
		GROUP BY p.name, p.project_name, p.status
		ORDER BY p.project_name
	""",
		(f'%"{user}"%',),
		as_dict=True,
	)

	return projects


@frappe.whitelist()
def quick_update_task(
	task_name: str,
	status: str | None = None,
	priority: str | None = None,
	exp_end_date: str | None = None,
	is_blocked: int | None = None,
	completed_by: str | None = None,
):
	"""
	Quick update for task status, priority, due date, or the blocked flag.
	Used for inline editing in My Tasks view.
	Returns updated task data.
	"""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)

	# Check if trying to set status to Completed
	if status == "Completed":
		incomplete_subtasks = _get_incomplete_subtasks(task_name)
		if incomplete_subtasks:
			subtask_names = ", ".join([s["subject"] for s in incomplete_subtasks[:3]])
			if len(incomplete_subtasks) > 3:
				subtask_names += " " + _("and {0} more").format(len(incomplete_subtasks) - 3)

			frappe.msgprint(
				_("Cannot complete task. {0} subtask(s) are not completed: {1}").format(
					len(incomplete_subtasks), subtask_names
				),
				title=_("Complete Subtasks First"),
				indicator="blue",
			)
			# Return current task state without changes
			return _get_task_response(task)

	# Update fields
	if status is not None:
		task.status = status
		if status == "Completed":
			task.progress = 100
			if completed_by:
				task.completed_by = completed_by

	if priority is not None:
		task.priority = priority

	if exp_end_date is not None:
		task.exp_end_date = exp_end_date if exp_end_date else None

	if is_blocked is not None:
		task.is_blocked = cint(is_blocked)

	task.save()

	return _get_task_response(task)


def _get_task_response(task):
	"""Helper to format task response with project info."""
	from frappe.utils import getdate, today

	project_name = None
	if task.project:
		project_name = frappe.db.get_value("Project", task.project, "project_name")

	completed_by_name = None
	if task.completed_by:
		completed_by_name = frappe.db.get_value("User", task.completed_by, "full_name")

	parent_subject = None
	if getattr(task, "parent_task", None):
		parent_subject = frappe.db.get_value("Task", task.parent_task, "subject")

	milestone = task.get("milestone")
	milestone_info = (
		frappe.db.get_value("Project Milestone", milestone, ["milestone_name", "color"], as_dict=True)
		if milestone
		else None
	) or {}

	return {
		"name": task.name,
		"subject": task.subject,
		"parent_task": getattr(task, "parent_task", None),
		"parent_subject": parent_subject,
		"status": task.status,
		"priority": task.priority,
		"project": task.project,
		"project_name": project_name,
		"exp_start_date": task.exp_start_date,
		"exp_end_date": task.exp_end_date,
		"reference_link": getattr(task, "reference_link", None),
		"description": task.description,
		"progress": task.progress,
		"expected_time": getattr(task, "expected_time", None),
		"_assign": task._assign,
		"completed_by": task.completed_by,
		"completed_by_name": completed_by_name or task.completed_by,
		"modified": task.modified,
		"is_overdue": compute_is_overdue(task),
		"is_blocked": task.get("is_blocked"),
		"milestone": milestone,
		"milestone_name": milestone_info.get("milestone_name"),
		"milestone_color": milestone_info.get("color"),
		"subtask_count": frappe.db.count("Task", {"parent_task": task.name}),
		"subtask_done": frappe.db.count("Task", {"parent_task": task.name, "status": "Completed"}),
	}


@frappe.whitelist()
def shift_overdue_due_dates(limit: int = 100):
	"""
	Shift overdue tasks assigned to the current user by two days.
	"""
	require_project_hub_access()
	user = frappe.session.user
	if not limit or limit <= 0:
		limit = 100

	from frappe.utils import add_days, getdate, today

	today_date = getdate(today())
	tasks = frappe.get_all(
		"Task",
		filters={
			"_assign": ["like", f'%"{user}"%'],
			"exp_end_date": ["<", today_date],
			"status": ["not in", ["Completed", "Cancelled"]],
		},
		fields=["name", "exp_end_date"],
		limit=int(limit),
	)

	shifted = 0
	for task in tasks:
		due_date = task.get("exp_end_date")
		if not due_date:
			continue

		try:
			new_due = add_days(due_date, 2)
			frappe.db.set_value("Task", task["name"], "exp_end_date", new_due, update_modified=True)
			sync_task_todo_dates(task["name"], new_due)
			shifted += 1
		except Exception as exc:
			frappe.log_error(
				f"Failed to shift overdue task due date: {task['name']} ({exc})",
				"Shift Overdue Due Dates",
			)

	return {"shifted": shifted}


@frappe.whitelist()
def get_task_detail(task_name: str):
	"""
	Get full task details for drawer/edit view.
	"""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)

	return _get_task_response(task)


@frappe.whitelist()
def get_task_attachments(task_name: str):
	"""Get task attachments from File doctype."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)
	if not frappe.has_permission("Task", "read", doc=task):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Task", "attached_to_name": task_name},
		fields=["name", "file_name", "file_url", "file_size", "file_type", "content_hash", "is_private", "owner", "creation"],
		order_by="creation desc",
	)


@frappe.whitelist()
def find_matching_task_attachment(task_name: str):
	"""Return an existing task attachment with the same uploaded file content."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)
	if not frappe.has_permission("Task", "read", doc=task):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	uploaded_file = frappe.request.files.get("file")
	if not uploaded_file:
		frappe.throw(_("File is required"))

	content_hash = get_content_hash(uploaded_file.read())
	return frappe.db.get_value(
		"File",
		{
			"attached_to_doctype": "Task",
			"attached_to_name": task_name,
			"content_hash": content_hash,
		},
		["name", "file_name", "file_url", "file_size", "file_type", "content_hash"],
		as_dict=True,
	)


@frappe.whitelist()
def get_project_attachments(project_name: str):
	"""Get project attachments from File doctype."""
	require_project_hub_access()
	if not project_name:
		frappe.throw(_("Project name is required"))

	project = frappe.get_doc("Project", project_name)
	if not frappe.has_permission("Project", "read", doc=project):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	return frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Project", "attached_to_name": project_name},
		fields=["name", "file_name", "file_url", "file_size", "file_type", "is_private", "owner", "creation"],
		order_by="creation desc",
	)


@frappe.whitelist()
def get_mention_options():
	"""Return Projekt HUB users and user groups available for @mentions in comments.

	frappe.desk.search.get_names_for_mentions returns nothing for an empty
	search term, while the comment editor filters the full list client-side.
	"""
	require_project_hub_access()
	from frappe.desk.search import get_user_groups, get_users_for_mentions

	hub_users = set(get_projekt_hub_user_names())
	users = [
		row
		for row in frappe.cache.get_value("users_for_mentions", get_users_for_mentions)
		if row["id"] in hub_users
	]
	groups = frappe.cache.get_value("user_groups", get_user_groups)
	options = [{"id": row["id"], "value": row.get("value") or row["id"]} for row in users + groups]
	return sorted(options, key=lambda d: d["value"].lower())


@frappe.whitelist()
def get_task_comments(task_name: str):
	"""Get task comments from Comment doctype."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))

	task = frappe.get_doc("Task", task_name)
	if not frappe.has_permission("Task", "read", doc=task):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	return frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "Task",
			"reference_name": task_name,
			"comment_type": "Comment",
		},
		fields=["name", "comment_by", "comment_email", "content", "owner", "creation"],
		order_by="creation desc",
	)


@frappe.whitelist()
def add_task_comment(task_name: str, content: str):
	"""Add a comment to task using standard Frappe comment API."""
	require_project_hub_access()
	if not task_name:
		frappe.throw(_("Task name is required"))
	if not content or not content.strip():
		frappe.throw(_("Comment content is required"))

	task = frappe.get_doc("Task", task_name)
	if not frappe.has_permission("Task", "read", doc=task):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	comment = task.add_comment("Comment", text=content.strip())
	return {
		"name": comment.name,
		"comment_by": comment.comment_by,
		"comment_email": comment.comment_email,
		"content": comment.content,
		"owner": comment.owner,
		"creation": comment.creation,
	}


@frappe.whitelist()
def delete_task_attachment(file_name: str):
	"""Delete file attachment from task."""
	require_project_hub_access()
	if not file_name:
		frappe.throw(_("File name is required"))

	file_doc = frappe.get_doc("File", file_name)
	if file_doc.attached_to_doctype != "Task" or not file_doc.attached_to_name:
		frappe.throw(_("Attachment is not linked to a task"))

	task = frappe.get_doc("Task", file_doc.attached_to_name)
	if not frappe.has_permission("Task", "write", doc=task):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	frappe.delete_doc("File", file_name)
	return {"ok": True}


@frappe.whitelist()
def delete_project_attachment(file_name: str):
	"""Delete file attachment from project."""
	require_project_hub_access()
	if not file_name:
		frappe.throw(_("File name is required"))

	file_doc = frappe.get_doc("File", file_name)
	if file_doc.attached_to_doctype != "Project" or not file_doc.attached_to_name:
		frappe.throw(_("Attachment is not linked to a project"))

	project = frappe.get_doc("Project", file_doc.attached_to_name)
	if not frappe.has_permission("Project", "write", doc=project):
		frappe.throw(_("Not permitted"), frappe.PermissionError)

	frappe.delete_doc("File", file_name)
	return {"ok": True}


@frappe.whitelist()
def create_my_task(
	subject: str,
	project: str,
	parent_task: str | None = None,
	priority: str = "Medium",
	status: str = "Open",
	exp_end_date: str | None = None,
	description: str | None = None,
	expected_time: float | None = None,
):
	"""
	Create a new task and assign it to the current user.
	"""
	require_project_hub_access()
	if not subject or not project:
		frappe.throw(_("Subject and Project are required"))

	user = frappe.session.user

	# If parent_task is provided, ensure it's a group task
	if parent_task:
		parent = frappe.get_doc("Task", parent_task)
		if parent.status in ("Completed", "Cancelled"):
			frappe.throw(
				_("Cannot add a subtask to {0} because it is {1}").format(
					frappe.bold(parent.subject), _(parent.status)
				)
			)
		if not parent.is_group:
			parent.is_group = 1
			parent.save()

	# Create task
	task = frappe.get_doc(
		{
			"doctype": "Task",
			"subject": subject,
			"project": project,
			"parent_task": parent_task,
			"priority": priority,
			"status": status,
			"exp_end_date": exp_end_date,
			"description": description,
			"expected_time": expected_time,
		}
	)
	task.insert()

	# Assign to current user
	from frappe.desk.form.assign_to import add as add_assignment

	add_assignment(
		{
			"doctype": "Task",
			"name": task.name,
			"assign_to": [user],
		}
	)

	# Reload to get _assign field
	task.reload()

	return _get_task_response(task)


@frappe.whitelist()
def get_projects_settings():
	"""
	Get Projects Settings including global default activity type.
	Returns a dict with all settings values.
	"""
	require_project_hub_access()
	try:
		# Get the single Projects Settings document
		settings = frappe.get_single("Projects Settings")

		return {
			"default_activity_type": settings.get("default_activity_type"),
			# Add other settings fields as needed
			"ignore_workstation_time_overlap": settings.get("ignore_workstation_time_overlap", False),
			"ignore_user_time_overlap": settings.get("ignore_user_time_overlap", False),
			"ignore_employee_time_overlap": settings.get("ignore_employee_time_overlap", False),
			"fetch_timesheet_in_sales_invoice": settings.get("fetch_timesheet_in_sales_invoice", False),
		}
	except frappe.DoesNotExistError as e:
		frappe.log_error(f"Error fetching Projects Settings: {e!s}", "Projects Settings Error")
		# Return default values if settings not found
		return {
			"default_activity_type": None,
			"ignore_workstation_time_overlap": False,
			"ignore_user_time_overlap": False,
			"ignore_employee_time_overlap": False,
			"fetch_timesheet_in_sales_invoice": False,
		}


@frappe.whitelist()
def get_project_summary(project: str) -> dict:
	"""Return KPI summary for the Project form dashboard (time remaining, task %, milestone statuses)."""
	require_project_hub_access()
	from frappe.utils import date_diff, getdate
	from frappe.utils import today as frappe_today

	project_doc = frappe.get_doc("Project", project)

	days = None
	is_overdue = False
	if project_doc.expected_end_date:
		days = date_diff(getdate(project_doc.expected_end_date), getdate(frappe_today()))
		is_overdue = days < 0

	row = frappe.db.sql(
		"""
		SELECT
			COUNT(*) AS total,
			SUM(CASE WHEN status = 'Completed' THEN 1 ELSE 0 END) AS completed
		FROM `tabTask`
		WHERE project = %s AND COALESCE(is_group, 0) = 0
		""",
		project,
		as_dict=True,
	)[0]

	milestones = frappe.get_all("Project Milestone", filters={"project": project}, fields=["status"])
	by_status = {"Open": 0, "In Progress": 0, "Completed": 0, "Cancelled": 0}
	for m in milestones:
		s = m.status or "Open"
		by_status[s] = by_status.get(s, 0) + 1

	return {
		"time_remaining": {
			"days": days,
			"is_overdue": is_overdue,
			"has_end_date": bool(project_doc.expected_end_date),
		},
		"tasks": {
			"total": cint(row.total),
			"completed": cint(row.completed),
			"percent_complete": flt(project_doc.percent_complete or 0),
		},
		"milestones": {
			"total": len(milestones),
			"has_milestones": len(milestones) > 0,
			"by_status": by_status,
		},
	}
