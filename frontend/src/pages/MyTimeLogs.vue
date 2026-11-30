<script setup>
import { ref, computed, onMounted, watch } from "vue";
import { useDebounceFn } from "@vueuse/core";
import {
	Timer,
	Search,
	Filter,
	X,
	RefreshCw,
	Pencil,
	AlertCircle,
	Trash2,
	ArrowUpDown,
	Calendar as CalendarIcon,
	List,
	CalendarDays,
	ChevronLeft,
	ChevronRight,
	CheckCircle,
	Plus,
	Send,
	Hourglass,
	XCircle,
	Undo2,
	ExternalLink,
} from "lucide-vue-next";
import OutlinerNav from "../components/OutlinerNav.vue";
import BackToDeskButton from "../components/BackToDeskButton.vue";
import { useMyTimeLogsStore } from "../stores/myTimeLogsStore";
import { useTaskStore } from "../stores/taskStore";
import { getRealWindow, translate } from "../utils/translation";
import DatePickerField from "../components/DatePickerField.vue";
import TimeLogModal from "../components/TimeLogModal.vue";
import TimeLogTaskPicker from "../components/mytimelogs/TimeLogTaskPicker.vue";
import {
	getApprovalBadge,
	getToneClasses,
	isApprovedLog,
	isEditableLog,
	isPendingLog,
	isRejectedLog,
	rejectedTimesheets,
	summarizeApproval,
	timesheetsToSend,
} from "../utils/timesheetApproval";

const store = useMyTimeLogsStore();
const taskStore = useTaskStore();
const realWindow = getRealWindow();

const showFilters = ref(false);
const searchInput = ref("");
const editModalOpen = ref(false);

// "Add time" (FAB): pick a task, then the same time entry modal as on tasks.
const taskPickerOpen = ref(false);
const timeLogTask = ref(null);

function openAddTime() {
	timeLogTask.value = null;
	taskPickerOpen.value = true;
}

function onTaskPicked(task) {
	taskPickerOpen.value = false;
	timeLogTask.value = task;
}

async function handleAddTimeSave(timelogData, reenableForm) {
	try {
		await store.createTimelog(timelogData);
		timeLogTask.value = null;
		showAlert(translate("Time entry saved"), "green");
		await store.fetchLogs();
	} catch (error) {
		// apiCall already shows the server's message; keep the form for a retry.
		console.error("Failed to save time entry:", error);
		showAlert(translate("Failed to save time entry"), "red");
		reenableForm?.();
	}
}
const savingEdit = ref(false);
const editForm = ref({
	timelog_name: "",
	hours: "",
	activity_type: "",
	description: "",
	from_time: "",
	to_time: "",
	project: "",
	is_billable: false,
});

// Helper function for week calculations
function getWeekStart(date) {
	const d = new Date(date);
	const day = d.getDay();
	const diff = d.getDate() - day + (day === 0 ? -6 : 1); // Adjust when day is Sunday
	return new Date(d.setDate(diff));
}

// Helper function to get local date string in YYYY-MM-DD format
function getLocalDateString(date) {
	const year = date.getFullYear();
	const month = String(date.getMonth() + 1).padStart(2, "0");
	const day = String(date.getDate()).padStart(2, "0");
	return `${year}-${month}-${day}`;
}

// View mode and sorting
const viewMode = ref("list"); // 'list' | 'calendar' | 'week'
const sortBy = ref("date");
const sortOrder = ref("desc");

// Week view - selected day
const selectedDayStr = ref(null);

// Calendar navigation
const currentCalendarDate = ref(new Date());

// Week view navigation
const currentWeekStart = ref(getWeekStart(new Date()));

const userLocale = computed(() => {
	const localeFromBoot = realWindow?.frappe?.boot?.lang;
	if (localeFromBoot) return localeFromBoot;
	if (typeof navigator !== "undefined" && navigator.language) return navigator.language;
	return "en-US";
});

const dateFormatter = computed(
	() =>
		new Intl.DateTimeFormat(userLocale.value, {
			year: "numeric",
			month: "2-digit",
			day: "2-digit",
			hour: "2-digit",
			minute: "2-digit",
		})
);

const hoursFormatter = computed(
	() => new Intl.NumberFormat(userLocale.value, { minimumFractionDigits: 0, maximumFractionDigits: 2 })
);

// "To Send" = drafts and rejected entries, see APPROVAL_STATUS_FILTERS in api/project_hub.py
const statusOptions = ["To Send", "Draft", "Pending Approval", "Rejected", "Approved", "Billed"];

const projectOptions = computed(() => {
	const map = new Map();
	store.projectChoices.forEach((project) => {
		map.set(project.name, {
			value: project.name,
			label: project.project_name || project.name,
		});
	});
	store.timelogs.forEach((log) => {
		if (log.project && !map.has(log.project)) {
			map.set(log.project, {
				value: log.project,
				label: log.project_name || log.project,
			});
		}
	});
	return Array.from(map.values());
});

const activityTypeOptions = computed(() => {
	if (taskStore.activityTypes.length > 0) {
		return taskStore.activityTypes;
	}
	const set = new Set();
	store.timelogs.forEach((log) => {
		if (log.activity_type) {
			set.add(log.activity_type);
		}
	});
	return Array.from(set.values());
});

const totalHours = computed(() =>
	store.timelogs.reduce((sum, log) => sum + (parseFloat(log.hours) || 0), 0)
);

// Hours per approval stage: to send (draft or rejected), pending, approved
const approval = computed(() => summarizeApproval(store.timelogs));
const toSend = computed(() => timesheetsToSend(store.timelogs));
const rejectedNotices = computed(() => rejectedTimesheets(store.timelogs));
const sendingForApproval = ref(false);
const sendingTimelog = ref("");

function percentageOf(hours) {
	if (totalHours.value === 0) return 0;
	return (hours / totalHours.value) * 100;
}

const approvedPercentage = computed(() => percentageOf(approval.value.approvedHours));
const pendingPercentage = computed(() => percentageOf(approval.value.pendingHours));
const toSendPercentage = computed(() => percentageOf(approval.value.toSendHours));

// Sorted and filtered timelogs
const sortedTimelogs = computed(() => {
	const logs = [...store.timelogs];

	logs.sort((a, b) => {
		let compareValue = 0;

		switch (sortBy.value) {
			case "date":
				compareValue = new Date(a.from_time || a.creation) - new Date(b.from_time || b.creation);
				break;
			case "status":
				compareValue = getApprovalBadge(a).label.localeCompare(getApprovalBadge(b).label);
				break;
			case "project":
				compareValue = (a.project_name || a.project || "").localeCompare(b.project_name || b.project || "");
				break;
			case "hours":
				compareValue = (parseFloat(a.hours) || 0) - (parseFloat(b.hours) || 0);
				break;
			default:
				compareValue = 0;
		}

		return sortOrder.value === "asc" ? compareValue : -compareValue;
	});

	return logs;
});

function emptyDayData() {
	return { logs: [], totalHours: 0, draftHours: 0, pendingHours: 0, approvedHours: 0 };
}

// Calendar view data - group logs by date
const calendarData = computed(() => {
	const data = {};

	sortedTimelogs.value.forEach((log) => {
		const date = log.from_time ? log.from_time.split(" ")[0] : log.creation?.split(" ")[0];
		if (!date) return;

		if (!data[date]) {
			data[date] = emptyDayData();
		}

		data[date].logs.push(log);
		const hours = parseFloat(log.hours) || 0;
		data[date].totalHours += hours;

		if (isEditableLog(log)) {
			data[date].draftHours += hours;
		} else if (isPendingLog(log)) {
			data[date].pendingHours += hours;
		} else if (isApprovedLog(log)) {
			data[date].approvedHours += hours;
		}
	});

	return data;
});

// Week view data - get days for current week
const weekDays = computed(() => {
	const days = [];
	const start = new Date(currentWeekStart.value);

	for (let i = 0; i < 7; i++) {
		const date = new Date(start);
		date.setDate(start.getDate() + i);
		const dateStr = getLocalDateString(date);

		days.push({
			date: date,
			dateStr: dateStr,
			data: calendarData.value[dateStr] || emptyDayData(),
		});
	}

	return days;
});

// Calendar month data
const calendarMonth = computed(() => {
	const year = currentCalendarDate.value.getFullYear();
	const month = currentCalendarDate.value.getMonth();

	const firstDay = new Date(year, month, 1);
	const startDate = new Date(firstDay);
	const dayOfWeek = firstDay.getDay();
	// Adjust for Monday-first week: Sunday goes back 6 days, Mon goes back 0
	const daysToSubtract = dayOfWeek === 0 ? 6 : dayOfWeek - 1;
	startDate.setDate(startDate.getDate() - daysToSubtract);

	const weeks = [];
	let currentWeek = [];
	const currentDate = new Date(startDate);
	const totalCells = 6 * 7; // 6 weeks to cover all possible layouts

	for (let cell = 0; cell < totalCells; cell++) {
		const dateStr = getLocalDateString(currentDate);
		const isCurrentMonth = currentDate.getMonth() === month;

		currentWeek.push({
			date: new Date(currentDate),
			dateStr,
			isCurrentMonth,
			data: calendarData.value[dateStr] || emptyDayData(),
		});

		if (currentWeek.length === 7) {
			weeks.push(currentWeek);
			currentWeek = [];
		}

		currentDate.setDate(currentDate.getDate() + 1);
	}

	// Remove trailing weeks with no days from current month
	while (
		weeks.length > 0 &&
		weeks[weeks.length - 1].every((day) => !day.isCurrentMonth)
	) {
		weeks.pop();
	}

	return weeks;
});

const activeFilterChips = computed(() => {
	const chips = [];
	if (store.filters.search) {
		chips.push({
			key: "search",
			label: `${translate("Search")}: ${store.filters.search}`,
		});
	}
	if (store.filters.status) {
		chips.push({
			key: "status",
			label: `${translate("Status")}: ${translate(store.filters.status)}`,
		});
	}
	if (store.filters.project) {
		const projectOption = projectOptions.value.find((item) => item.value === store.filters.project);
		chips.push({
			key: "project",
			label: `${translate("Project")}: ${
				projectOption?.label || store.filters.project
			}`,
		});
	}
	if (store.filters.activityType) {
		chips.push({
			key: "activityType",
			label: `${translate("Activity")}: ${store.filters.activityType}`,
		});
	}
	if (store.filters.startDate) {
		chips.push({
			key: "startDate",
			label: `${translate("Start date")}: ${formatChipDate(store.filters.startDate)}`,
		});
	}
	if (store.filters.endDate) {
		chips.push({
			key: "endDate",
			label: `${translate("End date")}: ${formatChipDate(store.filters.endDate)}`,
		});
	}
	return chips;
});

const debouncedSearch = useDebounceFn((value) => {
	store.setFilter("search", value);
	store.fetchLogs();
}, 300);

watch(searchInput, (value) => {
	debouncedSearch(value);
});

onMounted(async () => {
	if (taskStore.activityTypes.length === 0) {
		taskStore.fetchActivityTypes();
	}
	applyMonthPreset(0, false);
	await store.fetchProjectChoices();
	await store.fetchLogs();
});

function updateFilter(key, value) {
	store.setFilter(key, value);
	store.fetchLogs();
}

function resetFilters() {
	store.resetFilters();
	searchInput.value = "";
	store.fetchLogs();
}

function removeFilter(key) {
	if (key === "search") {
		searchInput.value = "";
	}
	store.setFilter(key, "");
	store.fetchLogs();
}

function formatChipDate(value) {
	if (!value) return "";
	const [year, month, day] = value.split("-");
	if (!year || !month || !day) return value;
	return `${day}.${month}.${year}`;
}

function applyMonthPreset(monthsAgo, shouldFetch = true) {
	const today = new Date();
	const year = today.getFullYear();
	const month = today.getMonth() - monthsAgo;
	const start = new Date(year, month, 1);
	const end = new Date(year, month + 1, 0);

	const formatDate = (date) => {
		const pad = (n) => String(n).padStart(2, "0");
		return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
	};
	store.setFilter("startDate", formatDate(start));
	store.setFilter("endDate", formatDate(end));
	if (shouldFetch) {
		store.fetchLogs();
	}
}

function toggleSort(field) {
	if (sortBy.value === field) {
		sortOrder.value = sortOrder.value === "asc" ? "desc" : "asc";
	} else {
		sortBy.value = field;
		sortOrder.value = "desc";
	}
}

function navigateCalendar(direction) {
	const newDate = new Date(currentCalendarDate.value);
	newDate.setMonth(newDate.getMonth() + direction);
	currentCalendarDate.value = newDate;
}

function navigateWeek(direction) {
	const newDate = new Date(currentWeekStart.value);
	newDate.setDate(newDate.getDate() + direction * 7);
	currentWeekStart.value = newDate;
	selectedDayStr.value = null;
}

function toggleDaySelection(dateStr) {
	selectedDayStr.value = selectedDayStr.value === dateStr ? null : dateStr;
}

const selectedDayData = computed(() => {
	if (!selectedDayStr.value) return null;
	return weekDays.value.find((d) => d.dateStr === selectedDayStr.value) || null;
});

function goToToday() {
	if (viewMode.value === "calendar") {
		currentCalendarDate.value = new Date();
	} else if (viewMode.value === "week") {
		currentWeekStart.value = getWeekStart(new Date());
	}
}

function formatMonthYear(date) {
	return new Intl.DateTimeFormat(userLocale.value, {
		year: "numeric",
		month: "long",
	}).format(date);
}

function formatDayName(date) {
	return new Intl.DateTimeFormat(userLocale.value, { weekday: "short" }).format(date);
}

function formatDayMonth(date) {
	return new Intl.DateTimeFormat(userLocale.value, {
		month: "short",
		day: "numeric",
	}).format(date);
}

function isToday(date) {
	const today = new Date();
	return (
		date.getDate() === today.getDate() &&
		date.getMonth() === today.getMonth() &&
		date.getFullYear() === today.getFullYear()
	);
}

function toggleToSendOnly() {
	const next = store.filters.status === "To Send" ? "" : "To Send";
	updateFilter("status", next);
}

const withdrawingTimesheet = ref("");

function openTimesheetInDesk(log) {
	if (!log?.timesheet_name) return;
	realWindow?.open(`/app/timesheet/${encodeURIComponent(log.timesheet_name)}`, "_blank", "noopener,noreferrer");
}

// Back to draft before anyone reviewed it; the whole timesheet goes back, not one entry.
async function handleWithdraw(log) {
	if (!isPendingLog(log) || withdrawingTimesheet.value) return;
	const entries = store.timelogs.filter((item) => item.timesheet_name === log.timesheet_name).length;
	const question = translate(
		"Withdraw this timesheet from approval? Its {0} entries go back to draft so you can correct them, then send them again.",
		[entries]
	);
	if (!confirm(question)) return;

	withdrawingTimesheet.value = log.timesheet_name;
	try {
		const result = await store.withdrawFromApproval([log.timesheet_name]);
		if (result?.withdrawn?.length) {
			showAlert(translate("Withdrawn from approval. You can correct the hours now."), "green");
		}
		(result?.failed || []).forEach((failure) => {
			showAlert(`${failure.timesheet}: ${failure.message}`, "red");
		});
		await store.fetchLogs();
	} catch (error) {
		console.error("Failed to withdraw from approval:", error);
		showAlert(translate("Failed to withdraw from approval"), "red");
	} finally {
		withdrawingTimesheet.value = "";
	}
}

async function handleSendForApproval() {
	const { timesheets, hours } = toSend.value;
	if (!timesheets.length || sendingForApproval.value) return;
	const question = translate(
		"Send {0} h for approval? Until the approver decides, these hours cannot be changed.",
		[formatHours(hours)]
	);
	if (!confirm(question)) return;

	sendingForApproval.value = true;
	try {
		const result = await store.sendForApproval(timesheets);
		if (result?.sent?.length) {
			showAlert(translate("Hours sent for approval"), "green");
		}
		(result?.failed || []).forEach((failure) => {
			showAlert(`${failure.timesheet}: ${failure.message}`, "red");
		});
		await store.fetchLogs();
	} catch (error) {
		console.error("Failed to send hours for approval:", error);
		showAlert(translate("Failed to send hours for approval"), "red");
	} finally {
		sendingForApproval.value = false;
	}
}

async function handleSendTimelogForApproval(log) {
	if (!isEditableLog(log) || sendingTimelog.value) return;
	const question = translate(
		"Send {0} h for approval? Until the approver decides, this entry cannot be changed.",
		[formatHours(log.hours)]
	);
	if (!confirm(question)) return;

	sendingTimelog.value = log.timelog_name;
	try {
		const result = await store.sendTimelogForApproval(log.timelog_name);
		if (result?.sent?.length) {
			showAlert(translate("Time entry sent for approval"), "green");
		}
		await store.fetchLogs();
	} catch (error) {
		console.error("Failed to send time entry for approval:", error);
		showAlert(translate("Failed to send time entry for approval"), "red");
	} finally {
		sendingTimelog.value = "";
	}
}

function formatDateTime(value) {
	if (!value) return "";
	const normalized = value.replace(" ", "T");
	const date = new Date(normalized);
	if (Number.isNaN(date.getTime())) return value;
	return dateFormatter.value.format(date);
}

function formatStartTime(log) {
	if (!log?.from_time) return "";
	return formatDateTime(log.from_time);
}

function formatHours(value) {
	const hours = parseFloat(value);
	if (Number.isNaN(hours)) return "0";
	return hoursFormatter.value.format(hours);
}

const expandedDescriptions = ref(new Set());

function toggleDescription(logName) {
	if (expandedDescriptions.value.has(logName)) {
		expandedDescriptions.value.delete(logName);
	} else {
		expandedDescriptions.value.add(logName);
	}
}

function isDescriptionExpanded(logName) {
	return expandedDescriptions.value.has(logName);
}

function getDescriptionText(log) {
	if (!log.description) return translate("No description");
	const limit = 100;
	if (log.description.length <= limit) {
		return log.description;
	}
	return isDescriptionExpanded(log.timelog_name)
		? log.description
		: `${log.description.slice(0, limit)}…`;
}

function shouldShowMoreButton(log) {
	return log.description && log.description.length > 100;
}

function getProjectInitial(log) {
	const label = log.project_name || log.project || "";
	return label.trim() ? label.trim().charAt(0).toUpperCase() : "P";
}

function getStatusBadgeClass(log) {
	return getToneClasses(getApprovalBadge(log).tone);
}

function getStatusLabel(log) {
	return translate(getApprovalBadge(log).label);
}

function toLocalInput(value) {
	if (!value) return "";
	const normalized = value.replace(" ", "T");
	const date = new Date(normalized);
	if (Number.isNaN(date.getTime())) return "";
	const pad = (num) => String(num).padStart(2, "0");
	return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
		date.getHours()
	)}:${pad(date.getMinutes())}`;
}

function toFrappeDateTime(value) {
	if (!value) return "";
	return `${value.replace("T", " ")}:00`;
}

function openEditModal(log) {
	if (!isEditableLog(log)) {
		showAlert(
			translate(
				isPendingLog(log)
					? "This time entry is waiting for approval and cannot be changed."
					: "Only draft time entries can be updated"
			),
			"orange"
		);
		return;
	}
	editForm.value = {
		timelog_name: log.timelog_name,
		hours: String(log.hours ?? ""),
		activity_type: log.activity_type || "",
		description: log.description || "",
		from_time: toLocalInput(log.from_time),
		to_time: toLocalInput(log.to_time),
		project: log.project || "",
		is_billable: Boolean(log.is_billable),
	};
	editModalOpen.value = true;
}

function closeEditModal() {
	editModalOpen.value = false;
	editForm.value = {
		timelog_name: "",
		hours: "",
		activity_type: "",
		description: "",
		from_time: "",
		to_time: "",
		project: "",
		is_billable: false,
	};
}

function showAlert(message, indicator = "blue") {
	if (realWindow?.frappe) {
		realWindow.frappe.show_alert({ message, indicator });
	}
}

async function handleEditSave() {
	if (!editForm.value.timelog_name) return;
	const hoursValue = parseFloat(editForm.value.hours);
	if (!Number.isFinite(hoursValue) || hoursValue <= 0) {
		showAlert(translate("Please enter a valid number of hours"), "red");
		return;
	}
	if (!editForm.value.activity_type) {
		showAlert(translate("Please select an activity type"), "red");
		return;
	}

	savingEdit.value = true;
	try {
		const payload = {
			hours: hoursValue,
			activity_type: editForm.value.activity_type,
			description: editForm.value.description || "",
			is_billable: editForm.value.is_billable ? 1 : 0,
		};
		if (editForm.value.from_time) {
			payload.from_time = toFrappeDateTime(editForm.value.from_time);
		}
		if (editForm.value.to_time) {
			payload.to_time = toFrappeDateTime(editForm.value.to_time);
		}
		if (editForm.value.project) {
			payload.project = editForm.value.project;
		}

		await store.updateTimelog(editForm.value.timelog_name, payload);
		await store.fetchLogs();
		closeEditModal();
		showAlert(translate("Time entry updated"), "green");
	} catch (error) {
		showAlert(translate("Failed to update time entry"), "red");
	} finally {
		savingEdit.value = false;
	}
}

async function handleDeleteLog(log) {
	if (!isEditableLog(log)) return;
	if (!confirm(translate("Are you sure you want to delete this draft time entry?"))) return;

	try {
		await store.deleteTimelog(log.timelog_name);
		showAlert(translate("Time entry deleted"), "green");
	} catch (error) {
		showAlert(translate("Failed to delete time entry"), "red");
	}
}
</script>

<template>
	<div class="min-h-screen bg-gray-50">
		<header class="bg-white border-b border-gray-200 sticky top-0 z-20">
			<div class="w-full px-4 sm:px-6 lg:px-8">
				<div class="flex items-center justify-between h-16">
					<div class="flex items-center gap-3">
						<Timer class="w-6 h-6 text-amber-600" />
						<h1 class="text-xl font-semibold text-gray-900">
							{{ translate("My Time Logs") }}
						</h1>
						<span
							v-if="store.total > 0"
							class="text-sm text-gray-500 bg-gray-100 px-2 py-0.5 rounded-full"
						>
							{{ store.total }}
						</span>
					</div>
					<div class="flex items-center gap-3 sm:gap-4">
						<OutlinerNav />
					</div>
				</div>
			</div>
		</header>

		<div class="bg-white border-b border-gray-200 sticky top-16 z-10">
			<div class="w-full px-4 sm:px-6 lg:px-8 py-3">
				<!-- Summary Cards Row -->
				<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 mb-4">
					<!-- Total Hours Card -->
					<div class="bg-gradient-to-br from-blue-50 to-blue-100 border border-blue-200 rounded-xl p-3 shadow-sm">
						<div class="flex items-center justify-between">
							<div>
								<p class="text-xs font-medium text-blue-700 uppercase tracking-wide">
									{{ translate("Total hours") }}
								</p>
								<p class="mt-1 text-3xl font-bold text-blue-900">
									{{ formatHours(totalHours) }}
								</p>
								<p class="text-xs text-blue-600 mt-0.5">
									{{ store.timelogs.length }} {{ translate("entries") }}
								</p>
							</div>
							<Timer class="w-10 h-10 text-blue-600 opacity-60" />
						</div>
					</div>

					<!-- To Send Card: drafts and rejected entries, with the send action -->
					<div class="bg-gradient-to-br from-amber-50 to-amber-100 border border-amber-200 rounded-xl p-3 shadow-sm">
						<div class="flex items-center justify-between">
							<div>
								<p class="text-xs font-medium text-amber-700 uppercase tracking-wide">
									{{ translate("To send") }}
								</p>
								<p class="mt-1 text-3xl font-bold text-amber-900">
									{{ formatHours(approval.toSendHours) }}
								</p>
								<p class="text-xs text-amber-700 mt-0.5">
									{{ approval.toSendCount }} {{ translate("entries") }}
									<span v-if="approval.rejectedCount" class="font-semibold text-red-700">
										· {{ approval.rejectedCount }} {{ translate("rejected") }}
									</span>
								</p>
							</div>
							<Pencil class="w-10 h-10 text-amber-600 opacity-60" />
						</div>
						<button
							v-if="toSend.timesheets.length"
							type="button"
							:disabled="sendingForApproval"
							class="mt-2 inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
							@click="handleSendForApproval"
						>
							<Send class="h-3.5 w-3.5" />
							{{ sendingForApproval ? translate("Sending...") : translate("Send for approval") }}
						</button>
					</div>

					<!-- Pending Approval Card -->
					<div class="bg-gradient-to-br from-orange-50 to-orange-100 border border-orange-200 rounded-xl p-3 shadow-sm">
						<div class="flex items-center justify-between">
							<div>
								<p class="text-xs font-medium text-orange-800 uppercase tracking-wide">
									{{ translate("Pending approval") }}
								</p>
								<p class="mt-1 text-3xl font-bold text-orange-900">
									{{ formatHours(approval.pendingHours) }}
								</p>
								<p class="text-xs text-orange-800 mt-0.5">
									{{ approval.pendingCount }} {{ translate("entries") }}
								</p>
							</div>
							<Hourglass class="w-10 h-10 text-orange-600 opacity-60" />
						</div>
					</div>

					<!-- Approved Hours Card -->
					<div class="bg-gradient-to-br from-emerald-50 to-emerald-100 border border-emerald-200 rounded-xl p-3 shadow-sm">
						<div class="flex items-center justify-between">
							<div>
								<p class="text-xs font-medium text-emerald-700 uppercase tracking-wide">
									{{ translate("Approved hours") }}
								</p>
								<p class="mt-1 text-3xl font-bold text-emerald-900">
									{{ formatHours(approval.approvedHours) }}
								</p>
								<p class="text-xs text-emerald-600 mt-0.5">
									{{ approval.approvedCount }} {{ translate("entries") }}
								</p>
							</div>
							<CheckCircle class="w-10 h-10 text-emerald-600 opacity-60" />
						</div>
					</div>
				</div>

				<!-- Progress Bar -->
				<div v-if="totalHours > 0" class="mb-4">
					<div class="flex items-center justify-between text-xs text-gray-600 mb-1.5">
						<span>{{ translate("Progress") }}</span>
						<span>{{ formatHours(approval.approvedHours) }} / {{ formatHours(totalHours) }} {{ translate("hrs approved") }}</span>
					</div>
					<div class="h-3 bg-gray-200 rounded-full overflow-hidden flex">
						<div
							class="bg-gradient-to-r from-emerald-500 to-emerald-600 transition-all duration-500"
							:style="{ width: `${approvedPercentage}%` }"
							:title="`${translate('Approved')}: ${formatHours(approval.approvedHours)} hrs (${approvedPercentage.toFixed(1)}%)`"
						></div>
						<div
							class="bg-gradient-to-r from-orange-400 to-orange-500 transition-all duration-500"
							:style="{ width: `${pendingPercentage}%` }"
							:title="`${translate('Pending approval')}: ${formatHours(approval.pendingHours)} hrs (${pendingPercentage.toFixed(1)}%)`"
						></div>
						<div
							class="bg-gradient-to-r from-amber-300 to-amber-400 transition-all duration-500"
							:style="{ width: `${toSendPercentage}%` }"
							:title="`${translate('To send')}: ${formatHours(approval.toSendHours)} hrs (${toSendPercentage.toFixed(1)}%)`"
						></div>
					</div>
					<div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 text-xs mt-1.5">
						<span class="flex items-center gap-1 text-emerald-700">
							<span class="w-3 h-3 rounded-full bg-emerald-500"></span>
							{{ approvedPercentage.toFixed(1) }}% {{ translate("Approved") }}
						</span>
						<span class="flex items-center gap-1 text-orange-800">
							<span class="w-3 h-3 rounded-full bg-orange-500"></span>
							{{ pendingPercentage.toFixed(1) }}% {{ translate("Pending approval") }}
						</span>
						<span class="flex items-center gap-1 text-amber-700">
							<span class="w-3 h-3 rounded-full bg-amber-400"></span>
							{{ toSendPercentage.toFixed(1) }}% {{ translate("To send") }}
						</span>
					</div>
				</div>

				<!-- Search and Filters Row -->
				<div class="flex flex-col lg:flex-row lg:items-center gap-3">
					<div class="relative flex-1 max-w-lg">
						<Search
							class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400"
						/>
						<input
							v-model="searchInput"
							type="text"
							:placeholder="translate('Search time logs...')"
							class="w-full pl-10 pr-4 py-2 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
						/>
						<button
							v-if="searchInput"
							@click="searchInput = ''"
							class="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600"
						>
							<X class="w-4 h-4" />
						</button>
					</div>

					<div class="flex items-center gap-2 flex-wrap">
						<!-- View Mode Toggle -->
						<div class="flex items-center gap-1 bg-gray-100 rounded-lg p-1">
							<button
								@click="viewMode = 'list'"
								:class="[
									'p-2 rounded-md transition-colors',
									viewMode === 'list'
										? 'bg-white text-amber-600 shadow-sm'
										: 'text-gray-600 hover:text-gray-900',
								]"
								:title="translate('List view')"
							>
								<List class="w-4 h-4" />
							</button>
							<button
								@click="viewMode = 'calendar'"
								:class="[
									'p-2 rounded-md transition-colors',
									viewMode === 'calendar'
										? 'bg-white text-amber-600 shadow-sm'
										: 'text-gray-600 hover:text-gray-900',
								]"
								:title="translate('Calendar view')"
							>
								<CalendarIcon class="w-4 h-4" />
							</button>
							<button
								@click="viewMode = 'week'"
								:class="[
									'p-2 rounded-md transition-colors',
									viewMode === 'week'
										? 'bg-white text-amber-600 shadow-sm'
										: 'text-gray-600 hover:text-gray-900',
								]"
								:title="translate('Week view')"
							>
								<CalendarDays class="w-4 h-4" />
							</button>
						</div>

						<!-- Sort Dropdown (only in list view) -->
						<div v-if="viewMode === 'list'" class="relative">
							<select
								v-model="sortBy"
								@change="sortOrder = 'desc'"
								class="pl-3 pr-8 py-2 text-sm border border-gray-300 rounded-lg bg-white hover:bg-gray-50 focus:ring-2 focus:ring-amber-500 focus:border-amber-500 appearance-none"
							>
								<option value="date">{{ translate("Sort by Date") }}</option>
								<option value="status">{{ translate("Sort by Status") }}</option>
								<option value="project">{{ translate("Sort by Project") }}</option>
								<option value="hours">{{ translate("Sort by Hours") }}</option>
							</select>
							<button
								@click="toggleSort(sortBy)"
								class="hub-tap absolute right-2 top-1/2 -translate-y-1/2 text-gray-500 hover:text-gray-700"
							>
								<ArrowUpDown class="w-4 h-4" />
							</button>
						</div>

						<button
							@click="showFilters = !showFilters"
							:class="[
								'flex items-center gap-2 px-3 py-2 text-sm rounded-lg border transition-colors',
								showFilters || store.hasActiveFilters
									? 'bg-amber-50 border-amber-200 text-amber-700'
									: 'border-gray-300 text-gray-700 hover:bg-gray-50',
							]"
						>
							<Filter class="w-4 h-4" />
							<span class="hidden sm:inline">{{ translate("Filters") }}</span>
							<span
								v-if="store.hasActiveFilters"
								class="w-2 h-2 rounded-full bg-amber-600"
							></span>
						</button>
						<button
							@click="toggleToSendOnly"
							:class="[
								'px-3 py-2 text-sm rounded-lg border transition-colors',
								store.filters.status === 'To Send'
									? 'bg-gray-900 border-gray-900 text-white'
									: 'border-gray-300 text-gray-700 hover:bg-gray-50',
							]"
						>
							{{ translate("To send only") }}
						</button>
						<button
							@click="store.fetchLogs()"
							:disabled="store.loading"
							class="p-2 text-gray-500 hover:text-gray-700 hover:bg-gray-100 rounded-lg transition-colors disabled:opacity-50"
							:title="translate('Refresh')"
						>
							<RefreshCw :class="['w-4 h-4', store.loading && 'animate-spin']" />
						</button>
					</div>
				</div>

				<Transition name="slide-fade">
					<div v-if="showFilters" class="mt-4 pt-4 border-t border-gray-200">
						<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("Start date") }}
								</label>
								<DatePickerField id="timelogs-filter-start" :model-value="store.filters.startDate" @update:model-value="updateFilter('startDate', $event)" />
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("End date") }}
								</label>
								<DatePickerField id="timelogs-filter-end" :model-value="store.filters.endDate" @update:model-value="updateFilter('endDate', $event)" />
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("Status") }}
								</label>
								<select
									:value="store.filters.status"
									@change="updateFilter('status', $event.target.value)"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm bg-white focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								>
									<option value="">{{ translate("All statuses") }}</option>
									<option v-for="status in statusOptions" :key="status" :value="status">
										{{ translate(status) }}
									</option>
								</select>
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("Project") }}
								</label>
								<select
									:value="store.filters.project"
									@change="updateFilter('project', $event.target.value)"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm bg-white focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								>
									<option value="">{{ translate("All projects") }}</option>
									<option
										v-for="project in projectOptions"
										:key="project.value"
										:value="project.value"
									>
										{{ project.label }}
									</option>
								</select>
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("Activity type") }}
								</label>
								<select
									:value="store.filters.activityType"
									@change="updateFilter('activityType', $event.target.value)"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm bg-white focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								>
									<option value="">{{ translate("All activities") }}</option>
									<option
										v-for="activity in activityTypeOptions"
										:key="activity"
										:value="activity"
									>
										{{ activity }}
									</option>
								</select>
							</div>
						</div>
						<div class="mt-4 flex flex-wrap gap-2">
							<button
								type="button"
								@click="applyMonthPreset(0)"
								class="px-3 py-2 text-sm font-semibold text-amber-600 border border-amber-200 rounded-lg hover:bg-amber-50"
							>
								{{ translate("Current month") }}
							</button>
							<button
								type="button"
								@click="applyMonthPreset(1)"
								class="px-3 py-2 text-sm font-semibold text-amber-600 border border-amber-200 rounded-lg hover:bg-amber-50"
							>
								{{ translate("Previous month") }}
							</button>
						</div>
						<div class="mt-4 flex items-center justify-between">
							<p class="text-xs text-gray-500">
								{{ translate("Filters apply to the list and totals below.") }}
							</p>
							<button
								type="button"
								@click="resetFilters"
								class="text-sm text-gray-500 hover:text-gray-700"
							>
								{{ translate("Clear filters") }}
							</button>
						</div>
					</div>
				</Transition>
			</div>
		</div>

		<div
			v-if="store.hasActiveFilters"
			class="w-full px-4 sm:px-6 lg:px-8 mt-3 flex flex-wrap items-center gap-2"
		>
			<div class="flex flex-wrap gap-2 items-center">
				<span
					v-for="chip in activeFilterChips"
					:key="chip.key"
					class="flex items-center gap-2 text-xs font-medium px-3 py-1 rounded-full border border-amber-200 bg-amber-50 text-amber-700"
				>
					{{ chip.label }}
					<button
						type="button"
						class="hub-tap flex rounded-full hover:bg-amber-100"
						@click="removeFilter(chip.key)"
					>
						<X class="w-3 h-3" />
					</button>
				</span>
			</div>
			<button
				type="button"
				@click="resetFilters"
				class="ml-2 px-3 py-1 text-xs font-semibold text-gray-600 border border-gray-300 rounded-full hover:bg-gray-100"
			>
				{{ translate("Reset all filters") }}
			</button>
		</div>

		<div class="w-full px-4 sm:px-6 lg:px-8 py-6">
			<!-- Rejected hours: what the approver said, before anything else -->
			<div
				v-if="rejectedNotices.length"
				class="mb-4 rounded-2xl border border-red-200 bg-red-50 p-4"
				role="alert"
			>
				<div class="flex items-start gap-3">
					<XCircle class="mt-0.5 h-5 w-5 shrink-0 text-red-600" />
					<div class="min-w-0 flex-1">
						<p class="text-sm font-semibold text-red-800">
							{{ translate("Some of your hours were rejected") }}
						</p>
						<p class="mt-0.5 text-sm text-red-700">
							{{ translate("Correct them, then send them for approval again.") }}
						</p>
						<ul class="mt-2 space-y-1">
							<li
								v-for="item in rejectedNotices"
								:key="item.timesheet"
								class="text-sm text-red-800 [overflow-wrap:anywhere]"
							>
								<span class="font-semibold">{{ formatHours(item.hours) }} h</span>
								<span v-if="item.reviewer"> · {{ item.reviewer }}</span>:
								{{ item.reason || translate("No reason given") }}
							</li>
						</ul>
						<button
							v-if="store.filters.status !== 'Rejected'"
							type="button"
							class="mt-2 text-xs font-semibold text-red-700 underline hover:text-red-800"
							@click="updateFilter('status', 'Rejected')"
						>
							{{ translate("Show rejected entries") }}
						</button>
					</div>
				</div>
			</div>

			<!-- LIST VIEW -->
			<div v-if="viewMode === 'list'" class="bg-white border border-gray-200 rounded-2xl shadow-sm overflow-hidden">
				<div v-if="store.loading" class="py-12 text-center">
					<div class="h-8 w-8 animate-spin rounded-full border-2 border-amber-500 border-t-transparent mx-auto"></div>
				</div>

				<div
					v-else-if="store.error"
					class="py-12 text-center text-sm text-red-600 flex items-center justify-center gap-2"
				>
					<AlertCircle class="w-4 h-4" />
					<span>{{ store.error }}</span>
				</div>

				<div v-else-if="sortedTimelogs.length === 0" class="py-12 text-center text-sm text-gray-500">
					{{ translate("No time entries found") }}
				</div>

				<div v-else class="space-y-4 p-4">
					<div v-for="log in sortedTimelogs" :key="log.timelog_name">
						<details
							class="group bg-white border border-gray-200 rounded-2xl shadow-sm overflow-hidden"
							open
						>
							<summary class="flex cursor-pointer items-center justify-between gap-3 px-4 py-3">
								<div class="flex items-center gap-3">
									<div
										class="flex items-center justify-center w-10 h-10 rounded-full bg-gray-100 text-sm font-semibold text-gray-700"
									>
										{{ getProjectInitial(log) }}
									</div>
									<div>
										<p class="text-sm font-semibold text-gray-900">
											{{ log.task_subject || log.task || translate("No task") }}
										</p>
										<p class="text-xs text-gray-500">
											{{ log.project_name || log.project || translate("No project") }}
										</p>
									</div>
								</div>
								<div class="flex flex-col items-end gap-1">
									<span
										class="px-3 py-1 text-xs font-semibold rounded-full"
										:class="getStatusBadgeClass(log)"
									>
										{{ getStatusLabel(log) }}
									</span>
										<p class="text-xs text-gray-500">{{ formatStartTime(log) }}</p>
								</div>
							</summary>

							<div class="px-4 pb-4 space-y-3 border-t border-gray-100">
								<div class="grid grid-cols-2 gap-4">
									<div>
										<p class="text-xs text-gray-500">{{ translate("Activity") }}</p>
										<p class="text-sm text-gray-700">{{ log.activity_type || "-" }}</p>
									</div>
									<div>
										<p class="text-xs text-gray-500">{{ translate("Hours") }}</p>
										<p class="text-sm font-semibold text-gray-900">
											{{ formatHours(log.hours) }}
										</p>
									</div>
								</div>

								<div>
									<p class="text-xs text-gray-500">{{ translate("Description") }}</p>
									<p class="text-sm text-gray-600 whitespace-pre-wrap break-words">
										{{ getDescriptionText(log) }}
									</p>
									<button
										v-if="shouldShowMoreButton(log)"
										type="button"
										@click="toggleDescription(log.timelog_name)"
										class="mt-2 text-xs font-semibold text-amber-600 hover:text-amber-700"
									>
										{{ isDescriptionExpanded(log.timelog_name)
											? translate("Show less")
											: translate("Show more") }}
									</button>
								</div>

								<div
									v-if="isRejectedLog(log)"
									class="rounded-lg border border-red-200 bg-red-50 px-3 py-2"
								>
									<p class="text-xs font-semibold text-red-800">
										{{ translate("Rejection Reason") }}<span v-if="log.reviewed_by_name"> · {{ log.reviewed_by_name }}</span>
									</p>
									<p class="text-sm text-red-700 whitespace-pre-wrap [overflow-wrap:anywhere]">
										{{ log.rejection_reason || translate("No reason given") }}
									</p>
								</div>
								<div
									v-else-if="isPendingLog(log)"
									class="flex flex-wrap items-center justify-between gap-2"
								>
									<p class="flex items-center gap-1.5 text-xs text-orange-800">
										<Hourglass class="h-3.5 w-3.5 shrink-0" />
										{{ translate("Waiting for approval. The entry is locked until the approver decides.") }}
									</p>
									<button
										type="button"
										:disabled="withdrawingTimesheet === log.timesheet_name"
										class="flex items-center gap-1 px-3 py-2 text-xs font-semibold text-orange-800 border border-orange-200 rounded-lg hover:bg-orange-50 disabled:opacity-50"
										:title="translate('Take the timesheet back to draft to correct it')"
										@click="handleWithdraw(log)"
									>
										<Undo2 class="w-4 h-4" />
										{{ translate("Withdraw") }}
									</button>
								</div>

								<div class="flex flex-wrap gap-2">
					<button
						v-if="isEditableLog(log)"
						type="button"
						:disabled="sendingTimelog === log.timelog_name"
						@click="handleSendTimelogForApproval(log)"
						class="flex items-center gap-1 px-3 py-2 text-xs font-semibold text-blue-700 border border-blue-200 rounded-lg hover:bg-blue-50 disabled:opacity-50"
					>
						<Send class="w-4 h-4" />
						{{ sendingTimelog === log.timelog_name ? translate("Sending...") : translate("Send for approval") }}
					</button>
									<button
										v-if="isEditableLog(log)"
										type="button"
										@click="openEditModal(log)"
										class="flex items-center gap-1 px-3 py-2 text-xs font-semibold text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-50"
									>
										<Pencil class="w-4 h-4" />
										{{ translate("Edit") }}
									</button>
									<button
										v-if="isEditableLog(log)"
										type="button"
										@click="handleDeleteLog(log)"
										class="flex items-center gap-1 px-3 py-2 text-xs font-semibold text-red-600 border border-red-200 rounded-lg hover:bg-red-50"
									>
										<Trash2 class="w-4 h-4" />
										{{ translate("Delete") }}
									</button>
									<button
										v-if="log.timesheet_name"
										type="button"
										@click="openTimesheetInDesk(log)"
										class="flex items-center gap-1 px-3 py-2 text-xs font-semibold text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-50"
										:title="translate('Open the timesheet in Desk')"
									>
										<ExternalLink class="w-4 h-4" />
										{{ translate("Open in Desk") }}
									</button>
								</div>
							</div>
						</details>
					</div>
				</div>
			</div>

			<!-- CALENDAR VIEW -->
			<div v-if="viewMode === 'calendar'" class="space-y-4">
				<!-- Calendar Navigation -->
				<div class="bg-white border border-gray-200 rounded-2xl shadow-sm p-4">
					<div class="flex items-center justify-between mb-4">
						<h2 class="text-lg font-semibold text-gray-900">
							{{ formatMonthYear(currentCalendarDate) }}
						</h2>
						<div class="flex items-center gap-2">
							<button
								@click="goToToday"
								class="px-3 py-2 text-sm font-medium text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-50"
							>
								{{ translate("Today") }}
							</button>
							<button
								@click="navigateCalendar(-1)"
								class="p-2 text-gray-500 hover:text-gray-700 hover:bg-gray-100 rounded-lg"
							>
								<ChevronLeft class="w-5 h-5" />
							</button>
							<button
								@click="navigateCalendar(1)"
								class="p-2 text-gray-500 hover:text-gray-700 hover:bg-gray-100 rounded-lg"
							>
								<ChevronRight class="w-5 h-5" />
							</button>
						</div>
					</div>

					<!-- Calendar Grid -->
					<div class="grid grid-cols-7 gap-2">
						<!-- Day headers -->
						<div
							v-for="day in ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']"
							:key="day"
							class="text-center text-xs font-semibold text-gray-500 uppercase py-2"
						>
							{{ translate(day) }}
						</div>

						<!-- Calendar days -->
						<div
							v-for="(day, index) in calendarMonth.flat()"
							:key="index"
							:class="[
								'min-h-24 p-2 rounded-lg border transition-colors',
								day.isCurrentMonth ? 'bg-white border-gray-200' : 'bg-gray-50 border-gray-100',
								isToday(day.date) && 'ring-2 ring-amber-500',
							]"
						>
							<div class="flex items-center justify-between mb-1">
								<span
									:class="[
										'text-sm font-medium',
										day.isCurrentMonth ? 'text-gray-900' : 'text-gray-400',
										isToday(day.date) && 'text-amber-600 font-bold',
									]"
								>
									{{ day.date.getDate() }}
								</span>
								<span
									v-if="day.data.totalHours > 0"
									class="text-xs font-semibold text-blue-600"
								>
									{{ formatHours(day.data.totalHours) }}h
								</span>
							</div>

							<!-- Hours breakdown -->
							<div v-if="day.data.totalHours > 0" class="space-y-1">
								<div
									v-if="day.data.approvedHours > 0"
									class="flex items-center justify-between text-xs"
								>
									<span class="text-emerald-600">{{ translate("Approved") }}</span>
									<span class="font-medium text-emerald-700">
										{{ formatHours(day.data.approvedHours) }}h
									</span>
								</div>
								<div
									v-if="day.data.pendingHours > 0"
									class="flex items-center justify-between text-xs"
								>
									<span class="text-orange-800">{{ translate("Pending") }}</span>
									<span class="font-medium text-orange-800">
										{{ formatHours(day.data.pendingHours) }}h
									</span>
								</div>
								<div
									v-if="day.data.draftHours > 0"
									class="flex items-center justify-between text-xs"
								>
									<span class="text-amber-600">{{ translate("To send") }}</span>
									<span class="font-medium text-amber-700">
										{{ formatHours(day.data.draftHours) }}h
									</span>
								</div>
								<div class="text-xs text-gray-500 mt-1">
									{{ day.data.logs.length }}<span class="hidden sm:inline"> {{ translate("entries") }}</span>
								</div>
							</div>
						</div>
					</div>
				</div>
			</div>

			<!-- WEEK VIEW -->
			<div v-if="viewMode === 'week'" class="space-y-4">
				<!-- Week Navigation -->
				<div class="bg-white border border-gray-200 rounded-2xl shadow-sm p-4">
					<div class="flex items-center justify-between mb-4">
						<h2 class="text-lg font-semibold text-gray-900">
							{{ translate("Week View") }} -
							{{ formatDayMonth(weekDays[0].date) }} - {{ formatDayMonth(weekDays[6].date) }}
						</h2>
						<div class="flex items-center gap-2">
							<button
								@click="goToToday"
								class="px-3 py-2 text-sm font-medium text-gray-700 border border-gray-300 rounded-lg hover:bg-gray-50"
							>
								{{ translate("This week") }}
							</button>
							<button
								@click="navigateWeek(-1)"
								class="p-2 text-gray-500 hover:text-gray-700 hover:bg-gray-100 rounded-lg"
							>
								<ChevronLeft class="w-5 h-5" />
							</button>
							<button
								@click="navigateWeek(1)"
								class="p-2 text-gray-500 hover:text-gray-700 hover:bg-gray-100 rounded-lg"
							>
								<ChevronRight class="w-5 h-5" />
							</button>
						</div>
					</div>

					<!-- Week Grid -->
					<div class="grid grid-cols-1 md:grid-cols-7 gap-3">
						<div
							v-for="day in weekDays"
							:key="day.dateStr"
							@click="toggleDaySelection(day.dateStr)"
							:class="[
								'bg-white border-2 rounded-xl p-3 transition-all cursor-pointer',
								selectedDayStr === day.dateStr
									? 'border-blue-500 ring-2 ring-blue-200 shadow-md'
									: isToday(day.date)
									? 'border-amber-500 shadow-lg hover:border-amber-400'
									: 'border-gray-200 hover:border-gray-300 hover:shadow-sm',
							]"
						>
							<!-- Day header -->
							<div class="mb-3">
								<div
									:class="[
										'text-xs font-medium uppercase',
										isToday(day.date) ? 'text-amber-600' : 'text-gray-500',
									]"
								>
									{{ formatDayName(day.date) }}
								</div>
								<div
									:class="[
										'text-lg font-bold',
										isToday(day.date) ? 'text-amber-600' : 'text-gray-900',
									]"
								>
									{{ day.date.getDate() }}
								</div>
							</div>

							<!-- Hours summary -->
							<div class="space-y-2 mb-3">
								<div class="flex items-center justify-between">
									<span class="text-xs font-medium text-gray-600">{{ translate("Total") }}</span>
									<span
										:class="[
											'text-sm font-bold',
											day.data.totalHours >= 8
												? 'text-emerald-600'
												: day.data.totalHours > 0
												? 'text-amber-600'
												: 'text-gray-400',
										]"
									>
										{{ formatHours(day.data.totalHours) }}h
									</span>
								</div>

								<!-- Goal progress bar (8 hours target) -->
								<div class="relative">
									<div class="h-2 bg-gray-100 rounded-full overflow-hidden">
										<div
											:class="[
												'h-full transition-all duration-500 rounded-full',
												day.data.totalHours >= 8
													? 'bg-emerald-500'
													: day.data.totalHours >= 4
													? 'bg-amber-500'
													: 'bg-blue-400',
											]"
											:style="{ width: `${Math.min((day.data.totalHours / 8) * 100, 100)}%` }"
										></div>
									</div>
									<div class="flex justify-between text-xs text-gray-500 mt-1">
										<span>0h</span>
										<span class="font-medium">8h</span>
									</div>
								</div>
							</div>

							<!-- Hours breakdown -->
							<div class="space-y-1.5">
								<div
									v-if="day.data.approvedHours > 0"
									class="flex items-center gap-2 text-xs"
								>
									<CheckCircle class="w-3 h-3 text-emerald-600" />
									<span class="text-emerald-700 font-medium">
										{{ formatHours(day.data.approvedHours) }}h {{ translate("approved") }}
									</span>
								</div>
								<div
									v-if="day.data.pendingHours > 0"
									class="flex items-center gap-2 text-xs"
								>
									<Hourglass class="w-3 h-3 text-orange-600" />
									<span class="text-orange-800 font-medium">
										{{ formatHours(day.data.pendingHours) }}h {{ translate("pending") }}
									</span>
								</div>
								<div
									v-if="day.data.draftHours > 0"
									class="flex items-center gap-2 text-xs"
								>
									<Pencil class="w-3 h-3 text-amber-600" />
									<span class="text-amber-700 font-medium">
										{{ formatHours(day.data.draftHours) }}h {{ translate("to send") }}
									</span>
								</div>
								<div v-if="day.data.logs.length > 0" class="text-xs text-gray-500 pt-1 border-t">
									{{ day.data.logs.length }} {{ translate("entries") }}
								</div>
							</div>

							<!-- Warning if no entries -->
							<div
								v-if="day.data.totalHours === 0 && day.date <= new Date()"
								class="mt-3 p-2 bg-red-50 border border-red-200 rounded-lg"
							>
								<p class="text-xs text-red-600 font-medium">
									{{ translate("No time logged") }}
								</p>
							</div>

							<!-- Success indicator -->
							<div
								v-if="day.data.totalHours >= 8"
								class="mt-3 p-2 bg-emerald-50 border border-emerald-200 rounded-lg flex items-center gap-2"
							>
								<CheckCircle class="w-4 h-4 text-emerald-600" />
								<p class="text-xs text-emerald-700 font-medium">
									{{ translate("Goal reached!") }}
								</p>
							</div>
						</div>
					</div>

					<!-- Selected day records -->
					<Transition name="slide-fade">
						<div v-if="selectedDayData" class="mt-4 border border-blue-200 rounded-xl overflow-hidden">
							<div class="flex items-center justify-between px-4 py-3 bg-blue-50 border-b border-blue-200">
								<div class="flex items-center gap-2">
									<CalendarDays class="w-4 h-4 text-blue-600" />
									<span class="text-sm font-semibold text-blue-900">
										{{
											new Intl.DateTimeFormat(userLocale, {
												weekday: "long",
												day: "numeric",
												month: "long",
											}).format(selectedDayData.date)
										}}
									</span>
									<span class="text-xs text-blue-600 bg-blue-100 px-2 py-0.5 rounded-full">
										{{ selectedDayData.data.logs.length }} {{ translate("entries") }}
									</span>
								</div>
								<button
									@click="selectedDayStr = null"
									class="p-1 text-blue-500 hover:text-blue-700 rounded"
								>
									<X class="w-4 h-4" />
								</button>
							</div>

							<div v-if="selectedDayData.data.logs.length === 0" class="px-4 py-8 text-center text-sm text-gray-500 bg-white">
								{{ translate("No time entries for this day") }}
							</div>

							<div v-else class="divide-y divide-gray-100 bg-white">
								<div
									v-for="log in selectedDayData.data.logs"
									:key="log.timelog_name"
									class="flex items-start gap-3 px-4 py-3 hover:bg-gray-50"
								>
									<div class="flex items-center justify-center w-8 h-8 rounded-full bg-gray-100 text-xs font-semibold text-gray-700 flex-shrink-0 mt-0.5">
										{{ getProjectInitial(log) }}
									</div>
									<div class="flex-1 min-w-0">
										<p class="text-sm font-medium text-gray-900 truncate">
											{{ log.task_subject || log.task || translate("No task") }}
										</p>
										<p class="text-xs text-gray-500 truncate">
											{{ log.project_name || log.project || translate("No project") }}
											<span v-if="log.activity_type"> · {{ log.activity_type }}</span>
										</p>
										<p v-if="log.description" class="text-xs text-gray-400 mt-0.5 line-clamp-2 [overflow-wrap:anywhere]">
											{{ log.description }}
										</p>
									</div>
									<div class="flex flex-col items-end gap-1 flex-shrink-0">
										<span class="text-sm font-bold text-gray-900">
											{{ formatHours(log.hours) }}h
										</span>
										<span
											class="px-2 py-0.5 text-xs font-medium rounded-full"
											:class="getStatusBadgeClass(log)"
										>
											{{ getStatusLabel(log) }}
										</span>
									</div>
									<div class="flex items-center gap-1 flex-shrink-0 ml-1">
										<button
											v-if="isEditableLog(log)"
											@click.stop="openEditModal(log)"
											class="p-1.5 text-gray-400 hover:text-gray-600 hover:bg-gray-100 rounded"
											:title="translate('Edit')"
										>
											<Pencil class="w-3.5 h-3.5" />
										</button>
										<button
											v-if="isEditableLog(log)"
											@click.stop="handleDeleteLog(log)"
											class="p-1.5 text-gray-400 hover:text-red-600 hover:bg-red-50 rounded"
											:title="translate('Delete')"
										>
											<Trash2 class="w-3.5 h-3.5" />
										</button>
									</div>
								</div>
							</div>

							<div class="px-4 py-2 bg-gray-50 border-t border-gray-200 flex items-center justify-between">
								<span class="text-xs text-gray-500">{{ translate("Total") }}</span>
								<span class="text-sm font-bold text-gray-900">
									{{ formatHours(selectedDayData.data.totalHours) }}h
								</span>
							</div>
						</div>
					</Transition>

					<!-- Week summary -->
					<div class="mt-4 grid grid-cols-1 md:grid-cols-3 gap-4">
						<div class="bg-blue-50 border border-blue-200 rounded-xl p-4">
							<p class="text-xs font-medium text-blue-700 uppercase">
								{{ translate("Week Total") }}
							</p>
							<p class="text-2xl font-bold text-blue-900 mt-1">
								{{ formatHours(weekDays.reduce((sum, d) => sum + d.data.totalHours, 0)) }}h
							</p>
							<p class="text-xs text-blue-600 mt-1">
								{{ translate("Target") }}: 40h
							</p>
						</div>
						<div class="bg-emerald-50 border border-emerald-200 rounded-xl p-4">
							<p class="text-xs font-medium text-emerald-700 uppercase">
								{{ translate("Days Completed") }}
							</p>
							<p class="text-2xl font-bold text-emerald-900 mt-1">
								{{ weekDays.filter(d => d.data.totalHours >= 8).length }} / 5
							</p>
							<p class="text-xs text-emerald-600 mt-1">
								{{ translate("Working days") }}
							</p>
						</div>
						<div class="bg-amber-50 border border-amber-200 rounded-xl p-4">
							<p class="text-xs font-medium text-amber-700 uppercase">
								{{ translate("Average/Day") }}
							</p>
							<p class="text-2xl font-bold text-amber-900 mt-1">
								{{
									formatHours(
										weekDays.reduce((sum, d) => sum + d.data.totalHours, 0) / 7
									)
								}}h
							</p>
							<p class="text-xs text-amber-600 mt-1">
								{{ translate("This week") }}
							</p>
						</div>
					</div>
				</div>
			</div>
		</div>

		<Transition name="fade">
			<div
				v-if="editModalOpen"
				class="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
			>
				<div class="bg-white rounded-2xl shadow-xl w-full max-w-2xl">
					<div class="flex items-center justify-between px-5 py-4 border-b border-gray-200">
						<h2 class="text-lg font-semibold text-gray-900">
							{{ translate("Edit draft time entry") }}
						</h2>
						<button
							type="button"
							@click="closeEditModal"
							class="p-2 rounded-lg text-gray-500 hover:text-gray-700 hover:bg-gray-100"
						>
							<X class="w-4 h-4" />
						</button>
					</div>
					<div class="p-5 space-y-4">
						<div class="grid grid-cols-1 md:grid-cols-2 gap-4">
							<div class="md:col-span-2">
								<label class="text-xs font-medium text-gray-500">
									{{ translate("Project") }}
								</label>
								<select
									v-model="editForm.project"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm bg-white focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								>
									<option value="">{{ translate("No project") }}</option>
									<option
										v-for="project in projectOptions"
										:key="project.value"
										:value="project.value"
									>
										{{ project.label }}
									</option>
								</select>
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("Hours") }}
								</label>
								<input
									v-model="editForm.hours"
									type="number"
									min="0"
									step="0.25"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								/>
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("Activity type") }}
								</label>
								<select
									v-model="editForm.activity_type"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm bg-white focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								>
									<option value="">{{ translate("Select activity") }}</option>
									<option
										v-for="activity in activityTypeOptions"
										:key="activity"
										:value="activity"
									>
										{{ activity }}
									</option>
								</select>
							</div>
							<div class="flex items-center gap-2 md:col-span-2">
								<input
									id="edit-timelog-is-billable"
									v-model="editForm.is_billable"
									type="checkbox"
									class="h-4 w-4 rounded border-gray-300 text-amber-600 focus:ring-amber-500"
								/>
								<label for="edit-timelog-is-billable" class="text-sm text-gray-700">
									{{ translate("Is Billable") }}
								</label>
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("From") }}
								</label>
								<input
									v-model="editForm.from_time"
									type="datetime-local"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								/>
							</div>
							<div>
								<label class="text-xs font-medium text-gray-500">
									{{ translate("To") }}
								</label>
								<input
									v-model="editForm.to_time"
									type="datetime-local"
									class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
								/>
							</div>
						</div>
						<div>
							<label class="text-xs font-medium text-gray-500">
								{{ translate("Description") }}
							</label>
							<textarea
								v-model="editForm.description"
								rows="3"
								class="mt-1 w-full rounded-lg border border-gray-300 px-3 py-2 text-sm focus:ring-2 focus:ring-amber-500 focus:border-amber-500"
							></textarea>
						</div>
					</div>
					<div class="px-5 py-4 border-t border-gray-200 flex items-center justify-end gap-2">
						<button
							type="button"
							@click="closeEditModal"
							class="px-4 py-2 text-sm text-gray-600 hover:text-gray-800"
						>
							{{ translate("Cancel") }}
						</button>
						<button
							type="button"
							@click="handleEditSave"
							:disabled="savingEdit"
							class="px-4 py-2 text-sm font-medium text-white bg-amber-600 hover:bg-amber-700 rounded-lg transition-colors disabled:opacity-60"
						>
							{{ savingEdit ? translate("Saving...") : translate("Save changes") }}
						</button>
					</div>
				</div>
			</div>
		</Transition>

		<BackToDeskButton />

		<!-- FAB: add a time entry (same as the "Add task" button of the project view) -->
		<button
			type="button"
			class="fixed bottom-6 right-6 z-40 flex h-14 w-14 items-center justify-center rounded-full bg-blue-600 text-white shadow-lg hover:bg-blue-700 active:scale-95 transition-all focus:outline-none focus:ring-4 focus:ring-blue-300"
			:title="translate('Add time')"
			:aria-label="translate('Add time')"
			@click="openAddTime"
		>
			<Plus class="h-6 w-6" />
		</button>

		<TimeLogTaskPicker
			v-if="taskPickerOpen"
			:recent-logs="store.timelogs"
			:fetch-tasks="store.fetchAssignableTasks"
			@select="onTaskPicked"
			@close="taskPickerOpen = false"
		/>

		<TimeLogModal
			v-if="timeLogTask"
			:task="timeLogTask"
			:show="!!timeLogTask"
			@close="timeLogTask = null"
			@save="handleAddTimeSave"
		/>
	</div>
</template>

<style scoped>
.slide-fade-enter-active {
	transition: all 0.3s ease-out;
}
.slide-fade-leave-active {
	transition: all 0.2s ease-in;
}
.slide-fade-enter-from,
.slide-fade-leave-to {
	opacity: 0;
	transform: translateY(-10px);
}

.fade-enter-active,
.fade-leave-active {
	transition: opacity 0.3s ease;
}
.fade-enter-from,
.fade-leave-to {
	opacity: 0;
}
</style>
