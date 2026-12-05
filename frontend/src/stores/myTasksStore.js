import { defineStore } from "pinia";
import { ref, computed } from "vue";
import { BOARD_STATUSES } from "../utils/taskStatus";
import { PRIORITY_VALUES } from "../utils/priority";
import { promptForCompletionAssignee } from "../utils/taskCompletion";

// Helper to get CSRF token
function getCsrfToken() {
	if (window.frappe && window.frappe.csrf_token && window.frappe.csrf_token !== "None") {
		return window.frappe.csrf_token;
	}
	if (window.csrf_token && window.csrf_token !== "{{ csrf_token }}") {
		return window.csrf_token;
	}
	return "";
}

// Helper for API calls with FormData
async function apiCall(method, params = {}) {
	const csrfToken = getCsrfToken();

	const formData = new FormData();
	Object.entries(params).forEach(([key, value]) => {
		if (value !== null && value !== undefined) {
			formData.append(key, value);
		}
	});

	const response = await fetch(`/api/method/${method}`, {
		method: "POST",
		headers: {
			"X-Frappe-CSRF-Token": csrfToken,
		},
		body: formData,
	});

	const data = await response.json();

	// Display server messages if present
	if (data._server_messages && window.frappe) {
		try {
			const messages = JSON.parse(data._server_messages);
			if (Array.isArray(messages)) {
				messages.forEach((msg) => {
					try {
						const msgData = JSON.parse(msg);
						if (msgData.message) {
							frappe.show_alert({
								message: msgData.message,
								indicator: msgData.indicator || "blue",
							});
						}
					} catch (e) {
						if (typeof msg === "string") {
							frappe.show_alert({ message: msg, indicator: "blue" });
						}
					}
				});
			}
		} catch (e) {
			console.error("Error parsing server messages:", e);
		}
	}

	if (!response.ok) {
		const errorMsg = data.exception || data._server_messages || "API Error";
		if (window.frappe) {
			frappe.show_alert({ message: errorMsg, indicator: "red" });
		}
		throw new Error(errorMsg);
	}
	return data.message;
}

export const useMyTasksStore = defineStore("myTasks", () => {
	// State
	const tasks = ref([]);
	const loading = ref(false);
	const error = ref(null);
	const total = ref(0);
	// Number of the user's completed tasks, shown on the board's "Completed"
	// list whatever the filters are (null until loaded). The cards themselves
	// come with the "Completed" status filter (see showCompleted).
	const completedTotal = ref(null);
	// Statuses never selected by showCompleted.
	const NOT_SHOWN_WITH_COMPLETED = ["Cancelled", "Template"];
	const selectedTask = ref(null);
	const inlineDropdown = ref(null); // { taskName: string, type: 'status' | 'priority' }
	const viewOptions = ref({
		groupByStatus: false,
		showHierarchy: false,
	});
	const expandedParents = ref(new Set());

	// Filter state
	const filters = ref({
		status: [],
		priority: [],
		project: null,
		dueFilter: null, // 'today', 'week', 'overdue', 'all'
		search: "",
		sortBy: "default",
		sortOrder: "asc", // 'asc' or 'desc'
	});

	// Metadata
	const projects = ref([]);
	const statuses = ref([]);
	const priorities = ref([]);
	const users = ref([]);

	// Whose tasks are listed: null = the session user. Managers may pick another user.
	const viewUser = ref(null);
	const canViewOthers = ref(false);
	const sessionUser = ref(null);
	const isViewingOther = computed(() => !!viewUser.value && viewUser.value !== sessionUser.value);

	function withViewUser(params) {
		return isViewingOther.value ? { ...params, user: viewUser.value } : params;
	}

	// Optimistic update tracking
	const pendingUpdates = ref(new Map());

	// Computed
	const hasActiveFilters = computed(() => {
		return (
			filters.value.status.length > 0 ||
			filters.value.priority.length > 0 ||
			filters.value.project ||
			filters.value.dueFilter ||
			filters.value.search
		);
	});

	// Actions
	async function fetchTasks() {
		loading.value = true;
		error.value = null;

		try {
			const params = {};

			if (filters.value.status.length > 0) {
				params.status = filters.value.status.join(",");
			}
			if (filters.value.priority.length > 0) {
				params.priority = filters.value.priority.join(",");
			}
			if (filters.value.project) {
				params.project = filters.value.project;
			}
			if (filters.value.dueFilter && filters.value.dueFilter !== "all") {
				params.due_filter = filters.value.dueFilter;
			}
			if (filters.value.search) {
				params.search = filters.value.search;
			}
			if (filters.value.sortBy) {
				params.sort_by = filters.value.sortBy;
			}
			if (filters.value.sortOrder) {
				params.sort_order = filters.value.sortOrder;
			}

			const [data] = await Promise.all([
				apiCall("erpnext_projekt_hub.api.project_hub.get_my_tasks", withViewUser(params)),
				fetchCompletedCount(),
			]);

			if (data) {
				tasks.value = data.tasks || [];
				total.value = data.total || 0;
			}
		} catch (err) {
			error.value = err.message || "Failed to fetch tasks";
			console.error("Failed to fetch my tasks:", err);
		} finally {
			loading.value = false;
		}
	}

	async function fetchProjects() {
		try {
			const data = await apiCall(
				"erpnext_projekt_hub.api.project_hub.get_my_tasks_projects",
				withViewUser({})
			);
			projects.value = data || [];
		} catch (err) {
			console.error("Failed to fetch projects:", err);
		}
	}

	async function fetchMetadata() {
		try {
			const [statusData, priorityData, userData] = await Promise.all([
				apiCall("erpnext_projekt_hub.api.project_hub.get_task_statuses", {}),
				apiCall("erpnext_projekt_hub.api.project_hub.get_task_priorities", {}),
				apiCall("erpnext_projekt_hub.api.project_hub.get_users", {}),
			]);
			statuses.value = statusData || [];
			priorities.value = priorityData || [];
			users.value = userData || [];
		} catch (err) {
			console.error("Failed to fetch metadata:", err);
			// Fallback values
			statuses.value = [...BOARD_STATUSES];
			priorities.value = [...PRIORITY_VALUES];
		}
	}

	async function fetchViewerContext() {
		try {
			const data = await apiCall("erpnext_projekt_hub.api.project_hub.get_task_viewer_context", {});
			canViewOthers.value = !!data?.can_view_others;
			sessionUser.value = data?.user || null;
		} catch (err) {
			console.error("Failed to fetch viewer context:", err);
			canViewOthers.value = false;
		}
	}

	async function setViewUser(user) {
		viewUser.value = user && user !== sessionUser.value ? user : null;
		filters.value.project = null;
		selectedTask.value = null;
		await Promise.all([fetchProjects(), fetchTasks()]);
	}

	async function fetchCompletedCount() {
		try {
			const data = await apiCall("erpnext_projekt_hub.api.project_hub.get_my_tasks", withViewUser({
				status: "Completed",
				limit: 1,
			}));
			completedTotal.value = Number(data?.total ?? 0);
		} catch (err) {
			console.error("Failed to count completed tasks:", err);
			completedTotal.value = null;
		}
	}

	// Add "Completed" to the status filter. Without any status filter (only open
	// tasks listed) select every status except Cancelled and Template instead.
	function showCompleted() {
		const selected = filters.value.status;
		if (selected.includes("Completed")) return;
		if (selected.length) {
			filters.value.status = [...selected, "Completed"];
		} else {
			const all = statuses.value.length ? statuses.value : BOARD_STATUSES;
			const next = all.filter((status) => !NOT_SHOWN_WITH_COMPLETED.includes(status));
			if (!next.includes("Completed")) next.push("Completed");
			filters.value.status = next;
		}
		return fetchTasks();
	}

	async function quickUpdateTask(taskName, updates) {
		if (updates.status === "Completed") {
			const completedBy = await promptForCompletionAssignee(taskName);
			if (completedBy === null) return null;
			if (completedBy) updates = { ...updates, completed_by: completedBy };
		}

		const touchesCompleted =
			updates.status !== undefined &&
			(updates.status === "Completed" ||
				tasks.value.find((t) => t.name === taskName)?.status === "Completed");

		// Optimistic update
		const taskIndex = tasks.value.findIndex((t) => t.name === taskName);
		if (taskIndex === -1) return;

		const originalTask = { ...tasks.value[taskIndex] };

		// Apply optimistic update
		tasks.value[taskIndex] = { ...tasks.value[taskIndex], ...updates };
		pendingUpdates.value.set(taskName, originalTask);

		try {
			const data = await apiCall("erpnext_projekt_hub.api.project_hub.quick_update_task", {
				task_name: taskName,
				...updates,
			});

			if (data) {
				// Update with server response
				tasks.value[taskIndex] = data;

				// Update selected task if it's the same
				if (selectedTask.value?.name === taskName) {
					selectedTask.value = data;
				}
			}

			pendingUpdates.value.delete(taskName);
			if (touchesCompleted) fetchCompletedCount();
			return data;
		} catch (err) {
			// Rollback on error
			if (pendingUpdates.value.has(taskName)) {
				tasks.value[taskIndex] = pendingUpdates.value.get(taskName);
				pendingUpdates.value.delete(taskName);
			}
			console.error("Failed to update task:", err);
			throw err;
		}
	}

	async function bulkUpdateTaskFields(taskNames, updates) {
		if (updates.status === "Completed") {
			const completedByByTask = {};
			for (const taskName of taskNames) {
				const completedBy = await promptForCompletionAssignee(taskName);
				if (completedBy === null) return null;
				if (completedBy) completedByByTask[taskName] = completedBy;
			}
			updates = { ...updates, completed_by_by_task: completedByByTask };
		}
		return apiCall("erpnext_projekt_hub.api.project_hub.bulk_update_task_fields", {
			task_names: JSON.stringify(taskNames),
			updates: JSON.stringify(updates),
		});
	}

	async function createTask(taskData) {
		try {
			const data = await apiCall(
				"erpnext_projekt_hub.api.project_hub.create_my_task",
				taskData
			);

			if (data) {
				// Add to beginning of list
				tasks.value.unshift(data);
				total.value++;

				if (window.frappe) {
					frappe.show_alert({
						message: "Task created successfully",
						indicator: "green",
					});
				}

				return data;
			}
		} catch (err) {
			console.error("Failed to create task:", err);
			throw err;
		}
	}

	async function updateTaskFull(taskName, updates, options = {}) {
		try {
			const data = await apiCall("erpnext_projekt_hub.api.project_hub.update_task", {
				task_name: taskName,
				...updates,
			});

			if (data) {
				const taskIndex = tasks.value.findIndex((t) => t.name === taskName);
				if (taskIndex !== -1) {
					// Merge with existing data (keep project_name etc)
					tasks.value[taskIndex] = { ...tasks.value[taskIndex], ...data };
				}

				if (selectedTask.value?.name === taskName) {
					selectedTask.value = { ...selectedTask.value, ...data };
				}

				if (options.showAlert !== false && window.frappe) {
					frappe.show_alert({
						message: "Task updated successfully",
						indicator: "green",
					});
				}

				return data;
			}
		} catch (err) {
			console.error("Failed to update task:", err);
			throw err;
		}
	}

	async function getTaskDetail(taskName) {
		try {
			const data = await apiCall("erpnext_projekt_hub.api.project_hub.get_task_detail", {
				task_name: taskName,
			});
			return data;
		} catch (err) {
			console.error("Failed to get task detail:", err);
			throw err;
		}
	}

	function selectTask(task) {
		selectedTask.value = task;
	}

	function clearSelection() {
		selectedTask.value = null;
	}

	function setViewOption(key, value) {
		viewOptions.value = { ...viewOptions.value, [key]: value };
		if (key === "showHierarchy" && value) {
			// B1: default collapsed
			expandedParents.value = new Set();
		}
		if (key === "showHierarchy" && !value) {
			expandedParents.value = new Set();
		}
	}

	function toggleViewOption(key) {
		setViewOption(key, !viewOptions.value?.[key]);
	}

	function toggleExpandParent(taskName) {
		const next = new Set(expandedParents.value);
		if (next.has(taskName)) {
			next.delete(taskName);
		} else {
			next.add(taskName);
		}
		expandedParents.value = next;
	}

	function openInlineDropdown(taskName, type) {
		inlineDropdown.value = { taskName, type };
	}

	function toggleInlineDropdown(taskName, type) {
		if (inlineDropdown.value?.taskName === taskName && inlineDropdown.value?.type === type) {
			inlineDropdown.value = null;
			return;
		}
		inlineDropdown.value = { taskName, type };
	}

	function closeInlineDropdown() {
		inlineDropdown.value = null;
	}

	function setFilter(key, value) {
		filters.value[key] = value;
	}

	function clearFilters() {
		filters.value = {
			status: [],
			priority: [],
			project: null,
			dueFilter: null,
			search: "",
			sortBy: "default",
			sortOrder: "asc",
		};
		fetchTasks();
	}

	function setSorting(column) {
		// Toggle sort order if clicking the same column
		if (filters.value.sortBy === column) {
			filters.value.sortOrder = filters.value.sortOrder === "asc" ? "desc" : "asc";
		} else {
			filters.value.sortBy = column;
			filters.value.sortOrder = "asc";
		}
		fetchTasks();
	}

	function toggleStatusFilter(status) {
		const index = filters.value.status.indexOf(status);
		if (index > -1) {
			filters.value.status.splice(index, 1);
		} else {
			filters.value.status.push(status);
		}
		fetchTasks();
	}

	function togglePriorityFilter(priority) {
		const index = filters.value.priority.indexOf(priority);
		if (index > -1) {
			filters.value.priority.splice(index, 1);
		} else {
			filters.value.priority.push(priority);
		}
		fetchTasks();
	}

	async function shiftOverdueDueDates(limit = 100) {
		try {
			const data = await apiCall(
				"erpnext_projekt_hub.api.project_hub.shift_overdue_due_dates",
				{ limit: Number(limit) }
			);
			return data;
		} catch (error) {
			console.error("Failed to shift overdue tasks:", error);
			throw error;
		}
	}

	// ==========================================================================
	// TIMELOG FUNCTIONS
	// ==========================================================================

	const taskTimelogs = ref({});
	const activityTypes = ref([]);
	const pendingTimelogKeys = ref(new Set());

	async function fetchActivityTypes() {
		try {
			const data = await apiCall(
				"erpnext_projekt_hub.api.project_hub.get_activity_types",
				{}
			);
			activityTypes.value = data || [];
			return data;
		} catch (error) {
			console.error("Failed to fetch activity types:", error);
			activityTypes.value = [];
		}
	}

	async function fetchTaskTimelogs(taskName) {
		try {
			const data = await apiCall("erpnext_projekt_hub.api.project_hub.get_task_timelogs", {
				task_name: taskName,
			});
			taskTimelogs.value[taskName] = data;
			return data;
		} catch (error) {
			console.error("Failed to fetch task timelogs:", error);
			throw error;
		}
	}

	async function createTimelog(timelogData) {
		const key = JSON.stringify([
			timelogData.task || "",
			timelogData.from_time || "",
			timelogData.to_time || "",
			timelogData.hours || "",
			timelogData.activity_type || "",
			timelogData.description || "",
			timelogData.is_billable || 0,
		]);

		if (pendingTimelogKeys.value.has(key)) {
			return null;
		}

		pendingTimelogKeys.value.add(key);
		try {
			const data = await apiCall(
				"erpnext_projekt_hub.api.project_hub.create_timelog",
				timelogData
			);
			// Refresh timelogs for this task
			if (timelogData.task) {
				await fetchTaskTimelogs(timelogData.task);
			}
			return data;
		} catch (error) {
			console.error("Failed to create timelog:", error);
			throw error;
		} finally {
			pendingTimelogKeys.value.delete(key);
		}
	}

	async function deleteTimelog(timelogName, taskName) {
		try {
			await apiCall("erpnext_projekt_hub.api.project_hub.delete_timelog", {
				timelog_name: timelogName,
			});
			// Refresh timelogs for this task
			if (taskName) {
				await fetchTaskTimelogs(taskName);
			}
			return true;
		} catch (error) {
			console.error("Failed to delete timelog:", error);
			throw error;
		}
	}

	return {
		// State
		tasks,
		loading,
		error,
		total,
		selectedTask,
		inlineDropdown,
		viewOptions,
		expandedParents,
		filters,
		projects,
		statuses,
		priorities,
		users,
		taskTimelogs,
		activityTypes,
		pendingTimelogKeys,
		completedTotal,
		viewUser,
		canViewOthers,
		sessionUser,
		isViewingOther,
		// Computed
		hasActiveFilters,
		// Actions
		fetchTasks,
		fetchCompletedCount,
		fetchViewerContext,
		setViewUser,
		showCompleted,
		fetchProjects,
		fetchMetadata,
		quickUpdateTask,
		bulkUpdateTaskFields,
		createTask,
		updateTaskFull,
		getTaskDetail,
		selectTask,
		setViewOption,
		toggleViewOption,
		toggleExpandParent,
		clearSelection,
		openInlineDropdown,
		toggleInlineDropdown,
		closeInlineDropdown,
		setFilter,
		clearFilters,
		toggleStatusFilter,
		togglePriorityFilter,
		shiftOverdueDueDates,
		setSorting,
		// Timelog actions
		fetchActivityTypes,
		fetchTaskTimelogs,
		createTimelog,
		deleteTimelog,
	};
});
