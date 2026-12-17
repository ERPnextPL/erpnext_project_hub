import { defineStore } from "pinia";
import { ref } from "vue";
import { readableApiError } from "../utils/timesheetApproval";
import { translate } from "../utils/translation";

function getCsrfToken() {
	if (window.frappe && window.frappe.csrf_token && window.frappe.csrf_token !== "None") {
		return window.frappe.csrf_token;
	}
	if (window.csrf_token && window.csrf_token !== "{{ csrf_token }}") {
		return window.csrf_token;
	}
	return "";
}

async function apiCall(method, params = {}) {
	const formData = new FormData();
	Object.entries(params).forEach(([key, value]) => {
		if (value !== null && value !== undefined && value !== "") formData.append(key, value);
	});

	let response;
	let data;
	try {
		response = await fetch(`/api/method/${method}`, {
			method: "POST",
			headers: { "X-Frappe-CSRF-Token": getCsrfToken() },
			body: formData,
		});
		data = await response.json();
	} catch {
		// no connection, or an error page instead of JSON
		throw new Error(translate("API Error"));
	}
	if (!response.ok) throw new Error(readableApiError(data, translate("API Error")));
	return data.message;
}

export const useTimesheetApprovalStore = defineStore("timesheetApproval", () => {
	const items = ref([]);
	const projects = ref([]);
	const employees = ref([]);
	const total = ref(0);
	const totalHours = ref(0);
	const hasMore = ref(false);
	const counts = ref({ pending: 0, rejected: 0 });
	const loading = ref(false);
	const error = ref("");
	let requestVersion = 0;

	async function fetchQueue(filters = {}) {
		const version = ++requestVersion;
		loading.value = true;
		error.value = "";
		try {
			const data = await apiCall("erpnext_projekt_hub.api.project_hub.get_timesheets_to_approve", filters);
			if (version !== requestVersion) return;
			items.value = data?.items || [];
			projects.value = data?.projects || [];
			employees.value = data?.employees || [];
			total.value = data?.total || 0;
			totalHours.value = data?.total_hours || 0;
			hasMore.value = Boolean(data?.has_more);
			counts.value = { pending: 0, rejected: 0, ...(data?.counts || {}) };
		} catch (err) {
			if (version !== requestVersion) return;
			error.value = err.message || translate("Failed to load approval queue");
		} finally {
			if (version === requestVersion) loading.value = false;
		}
	}

	async function approve(timesheet, billable = null) {
		return apiCall("erpnext_projekt_hub.api.project_hub.approve_timesheet_for_project_manager", {
			timesheet,
			billable: billable && Object.keys(billable).length ? JSON.stringify(billable) : "",
		});
	}

	async function setBillable(timesheet, billable) {
		return apiCall("erpnext_projekt_hub.api.project_hub.set_timesheet_billable", {
			timesheet,
			billable: JSON.stringify(billable),
		});
	}

	async function reject(timesheet, reason) {
		return apiCall("erpnext_projekt_hub.timesheet_approval.reject_timesheet", {
			timesheet,
			reason,
		});
	}

	return {
		items,
		projects,
		employees,
		total,
		totalHours,
		hasMore,
		counts,
		loading,
		error,
		fetchQueue,
		approve,
		setBillable,
		reject,
	};
});
