<script setup>
import { ref, watch, onMounted, onUnmounted, computed, nextTick } from "vue";
import { useTaskStore } from "../stores/taskStore";
import { TASK_STATUSES, getStatusSolid, isTaskActive } from "../utils/taskStatus";
import { escapeHtml } from "../utils/plainText";
import QuickAddTask from "./QuickAddTask.vue";
import DatePickerField from "./DatePickerField.vue";
import UserSelect from "./UserSelect.vue";
import { useTitle } from "@vueuse/core";
import TimeLogModal from "./TimeLogModal.vue?v=20241220-2030";
import dayjs from "dayjs";

import {
	X,
	ExternalLink,
	Maximize2,
	Minimize2,
	Calendar,
	User,
	Flag,
	Clock,
	CheckCircle2,
	Circle,
	FileText,
	MessageSquare,
	Paperclip,
	ChevronDown,
	ChevronRight,
	Plus,
	Trash2,
	Pencil,
	Diamond,
	Folder,
	Info,
	Image,
	Upload,
	Lock,
	Unlink,
	Link2,
} from "lucide-vue-next";
import { TextEditor } from "frappe-ui";
import { renderMarkdown } from "../utils/markdown";
import { toOpenableUrl } from "../utils/url";
import { getApprovalBadge, getToneClasses, isRejectedLog } from "../utils/timesheetApproval";

const realWindow = typeof globalThis !== "undefined" ? globalThis.window : undefined;
const translate = (text) => {
	return typeof realWindow !== "undefined" && typeof realWindow.__ === "function"
		? realWindow.__(text)
		: text;
};

const referenceLinkUrl = computed(() => toOpenableUrl(editableTask.value?.reference_link));

const isTouchDevice = computed(() => {
	return Boolean(realWindow?.matchMedia?.("(hover: none)").matches);
});

const props = defineProps({
	task: {
		type: Object,
		required: true,
	},
	// Opens another task in the panel. Hosts that do not show the project
	// store's selection (My Tasks) pass their own; otherwise the project store is used.
	selectTask: {
		type: Function,
		default: null,
	},
});

const ATTACHMENT_TYPE = "application/x-projekt-hub-attachment";

const emit = defineEmits(["close"]);

const store = useTaskStore();
const dateFields = new Set(["exp_start_date", "exp_end_date", "completed_on"]);

function normalizeDateValue(value) {
	if (!value) return "";
	if (typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
		return value;
	}
	const parsed = dayjs(value);
	return parsed.isValid() ? parsed.format("YYYY-MM-DD") : "";
}

function normalizeTaskForEdit(task) {
	const normalized = { ...task };
	dateFields.forEach((field) => {
		if (normalized[field]) {
			normalized[field] = normalizeDateValue(normalized[field]);
		}
	});
	return normalized;
}

// Local editable state
const editableTask = ref(normalizeTaskForEdit(props.task));
const isSaving = ref(false);
const activeTab = ref("details");
const showTimeLogModal = ref(false);
const timelogsLoading = ref(false);
const showMarkdownPreview = ref(false);
const isEditingDescription = ref(false);
const showShortcutsInfo = ref(false);
const shortcutsInfoRef = ref(null);
const showSubtaskInput = ref(false);

const descriptionMarkdownPreview = computed(() =>
	renderMarkdown(editableTask.value.description || "")
);

const descriptionPreviewButtonLabel = computed(() =>
	showMarkdownPreview.value
		? translate("Hide Markdown preview")
		: translate("Show Markdown preview")
);

const statusMenuOpen = ref(false);
const priorityMenuOpen = ref(false);
const headerStatusMenuOpen = ref(false);
const headerPriorityMenuOpen = ref(false);
const headerAttachmentsOpen = ref(false);
const headerAttachmentsRef = ref(null);
const headerDueDateOpen = ref(false);
const headerDueDateRef = ref(null);
const showDuePresets = ref(false);
const statusMenuRef = ref(null);
const priorityMenuRef = ref(null);
const headerStatusMenuRef = ref(null);
const headerPriorityMenuRef = ref(null);
const duePresetsRef = ref(null);
const dueLabelRef = ref(null);
const autosaveIndicatorVisible = ref(false);
let autosaveTimer = null;

const COLLAPSE_KEY = "task-detail-panel-sections";
const defaultSectionState = {
	details: true,
	timeLog: false,
	subtasks: true,
	attachments: false,
	comments: false,
	context: false,
};

function loadSectionStates() {
	if (typeof window === "undefined") {
		return { ...defaultSectionState };
	}
	try {
		const stored = window.localStorage.getItem(COLLAPSE_KEY);
		if (stored) {
			return { ...defaultSectionState, ...JSON.parse(stored) };
		}
	} catch (error) {
		console.error("Failed to load section state:", error);
	}
	return { ...defaultSectionState };
}

const sectionStates = ref(loadSectionStates());
const timeLogsFetched = ref(false);
const attachments = ref([]);
const attachmentsLoading = ref(false);
const attachmentsFetched = ref(false);
const comments = ref([]);
const commentsLoading = ref(false);
const commentsFetched = ref(false);
const commentText = ref("");
const commentMentions = ref([]);
const commentMentionOptions = { mentions: commentMentions };
const commentEditorRef = ref(null);
const isCommentDragOver = ref(false);
const commentAttachmentUploading = ref(false);
const commentSubmitting = ref(false);
const commentHasContent = computed(
	() => stripHtml(commentText.value).length > 0 || /<img[^>]*>/i.test(commentText.value)
);
const uploadProgress = ref(0);
const isUploading = ref(false);
const fileInputRef = ref(null);
const isDragOver = ref(false);
const dueInputRef = ref(null);
const assigneeControlRef = ref(null);
const timeLogModalHours = ref(1);
const timeLogModalAutoFocus = ref(false);
const editingTimelog = ref(null);
const shortcutHighlight = ref(null);
let shortcutHighlightTimer = null;
const showDetailsSkeleton = computed(() => isSaving.value && sectionStates.value.details);
const showTimeLogSkeleton = computed(() => timelogsLoading.value && sectionStates.value.timeLog);
const dateValidationError = ref("");
const isFullscreen = ref(false);

watch(
	() => props.task,
	(newTask) => {
		const sameTask = Boolean(descriptionSession) && newTask?.name === descriptionSession.task;
		const keepDescriptionDraft = isEditingDescription.value && sameTask;
		const draftDescription = editableTask.value.description;
		if (descriptionSession && !sameTask) {
			// Switched to another task while editing: persist the draft of the previous one
			// (editableTask still holds it here) and end that editing session.
			flushDescriptionAutosave();
			endDescriptionSession();
		}
		editableTask.value = normalizeTaskForEdit(newTask);
		if (keepDescriptionDraft) {
			// The task object was refreshed (e.g. after an autosave or another field update);
			// keep the user's in-progress description instead of wiping it.
			editableTask.value.description = draftDescription;
			return;
		}
		attachmentsFetched.value = false;
		attachments.value = [];
		commentsFetched.value = false;
		comments.value = [];
		commentText.value = "";
		commentMentions.value = [];
		isEditingDescription.value = false;
		showMarkdownPreview.value = false;
		showSubtaskInput.value = false;
		ensureCommentsLoaded();
		ensureAttachmentsLoaded();
		ensureTimeLogsLoaded();
	},
	{ deep: true }
);

watch(
	() => [editableTask.value.exp_start_date, editableTask.value.exp_end_date],
	() => {
		validateDates();
	},
	{ immediate: true }
);

// Load metadata on mount
onMounted(() => {
	if (store.taskStatuses.length === 0) {
		store.fetchTaskStatuses();
	}
	if (store.taskPriorities.length === 0) {
		store.fetchTaskPriorities();
	}
	fetchCommentMentions();
	ensureCommentsLoaded();
	ensureAttachmentsLoaded();
	ensureTimeLogsLoaded();
});

const statusPalette = Object.fromEntries(
	TASK_STATUSES.map((status) => {
		const solid = getStatusSolid(status);
		return [status, { icon: solid.icon, label: solid.label, bg: solid.bg, text: solid.class }];
	})
);

const priorityPalette = {
	Low: {
		label: translate("Low"),
		bg: "bg-slate-100 border border-slate-200",
		text: "text-slate-700",
	},
	Medium: {
		label: translate("Medium"),
		bg: "bg-amber-100 border border-amber-200",
		text: "text-amber-700",
	},
	High: {
		label: translate("High"),
		bg: "bg-orange-100 border border-orange-200",
		text: "text-orange-700",
	},
	Urgent: {
		label: translate("Urgent"),
		bg: "bg-red-100 border border-red-200",
		text: "text-red-700",
	},
};

const statusOptions = computed(() =>
	store.taskStatuses
		.filter((status) => status !== "Template")
		.map((status) => ({
			value: status,
			palette: statusPalette[status] || statusPalette.Open,
		}))
);

const priorityOptions = computed(() =>
	store.taskPriorities.map((priority) => ({
		value: priority,
		palette: priorityPalette[priority] || priorityPalette.Medium,
	}))
);

const currentStatusPalette = computed(
	() => statusPalette[editableTask.value.status] || statusPalette.Open
);

const currentPriorityPalette = computed(
	() => priorityPalette[editableTask.value.priority] || priorityPalette.Medium
);

const isClosed = computed(() =>
	["Completed", "Cancelled"].includes(editableTask.value.status)
);

const taskIssueTitle = computed(() => editableTask.value.subject || props.task.subject || props.task.name);

useTitle(taskIssueTitle, {
	titleTemplate: "%s · Projekt HUB",
	restoreOnUnmount: () => "Projekt HUB",
});

const completedSubtasks = computed(() => {
	return directSubtasks.value.filter((item) => item.status === "Completed").length;
});

const taskCompletion = computed(() => {
	const totalSubtasks = directSubtasks.value.length;
	if (totalSubtasks > 0) {
		const percent = Math.round((completedSubtasks.value / totalSubtasks) * 100);
		return {
			source: "checklist",
			percent,
			label: `${completedSubtasks.value}/${totalSubtasks} subtasks done`,
			hint: percent >= 100 ? translate("Ready to close") : translate("Checklist progress"),
		};
	}

	const manualProgress = Number(editableTask.value.progress ?? props.task.progress ?? 0);
	return {
		source: "manual",
		percent: Math.max(0, Math.min(100, manualProgress)),
		label: `${manualProgress}%`,
		hint: translate("Manual progress"),
	};
});

const hasDescription = computed(() => Boolean((editableTask.value.description || "").trim()));

const currentMilestoneName = computed(() => {
	if (!editableTask.value.milestone) return null;
	const found = store.milestones.find((m) => m.name === editableTask.value.milestone);
	return found?.milestone_name || editableTask.value.milestone;
});

const directSubtasks = computed(() => {
	return projectTasks.value
		.filter((item) => item.parent_task === props.task.name)
		.sort((a, b) => (a.idx || 0) - (b.idx || 0));
});

const canAddSubtask = computed(() => {
	return isTaskActive(editableTask.value.status);
});

watch(canAddSubtask, (canAdd) => {
	if (!canAdd) {
		showSubtaskInput.value = false;
	}
});

const statusCycleOrder = computed(() => statusOptions.value.map((opt) => opt.value));

const priorityCycleOrder = computed(() => priorityOptions.value.map((opt) => opt.value));

const duePresetOptions = computed(() => [
	{
		label: translate("Tomorrow"),
		getDate: () => dayjs().add(1, "day"),
	},
	{
		label: translate("In a week"),
		getDate: () => dayjs().add(7, "day"),
	},
	{
		label: translate("End of month"),
		getDate: () => dayjs().endOf("month"),
	},
]);

// Milestone handling
async function handleMilestoneChange(event) {
	const newMilestone = event.target.value || null;
	const previousMilestone = editableTask.value.milestone;

	// Update local state immediately for UI feedback
	editableTask.value.milestone = newMilestone;

	try {
		const data = await store.assignTaskToMilestone(props.task.name, newMilestone);
		if (data) {
			Object.assign(editableTask.value, normalizeTaskForEdit(data));
		}
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: newMilestone
					? translate("Task assigned to milestone")
					: translate("Task removed from milestone"),
				indicator: "green",
			});
		}
	} catch (error) {
		// Revert on error
		editableTask.value.milestone = previousMilestone;
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Failed to update milestone"),
				indicator: "red",
			});
		}
	}
}

// Project change handling
async function handleProjectChange() {
	const newProject = editableTask.value.project;
	if (newProject === props.task.project) return;

	try {
		const data = await store.updateTask(props.task.name, { project: newProject });
		if (data) {
			Object.assign(editableTask.value, normalizeTaskForEdit(data));
		}
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Task project changed"),
				indicator: "green",
			});
		}
	} catch (error) {
		editableTask.value.project = props.task.project;
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Failed to change project"),
				indicator: "red",
			});
		}
	}
}

// --- Description autosave ---------------------------------------------------
// The draft is saved automatically (debounced while typing, immediately on blur,
// when switching tasks and when the panel closes), so clicking elsewhere never
// loses text that has already been typed.
const DESCRIPTION_AUTOSAVE_DELAY = 1000;
let descriptionAutosaveTimer = null;
// One editing session per "Edit" click: { task, original, lastSaved }.
// Save state lives on the session, so a late response for task A can never
// affect the save state of task B, and a pending timer can never write into
// a session other than the one it was scheduled for.
let descriptionSession = null;
let descriptionSaveChain = Promise.resolve();

function clearDescriptionAutosaveTimer() {
	if (descriptionAutosaveTimer) {
		clearTimeout(descriptionAutosaveTimer);
		descriptionAutosaveTimer = null;
	}
}

function endDescriptionSession() {
	clearDescriptionAutosaveTimer();
	descriptionSession = null;
}

function persistDescription(session, value) {
	const text = value || "";
	descriptionSaveChain = descriptionSaveChain.then(async () => {
		if (!session?.task || text === session.lastSaved) return;
		isSaving.value = true;
		try {
			await store.updateTask(session.task, { description: text });
			session.lastSaved = text;
			showAutosaveFeedback();
		} catch (error) {
			if (realWindow?.frappe) {
				realWindow.frappe.show_alert({
					message: translate("Failed to update field"),
					indicator: "red",
				});
			}
		} finally {
			isSaving.value = false;
		}
	});
	return descriptionSaveChain;
}

function flushDescriptionAutosave() {
	clearDescriptionAutosaveTimer();
	const session = descriptionSession;
	// Only save text that belongs to the session's task.
	if (!session || editableTask.value.name !== session.task) return descriptionSaveChain;
	return persistDescription(session, editableTask.value.description);
}

function hasUnsavedDescription() {
	return (
		Boolean(descriptionSession) &&
		editableTask.value.name === descriptionSession.task &&
		(editableTask.value.description || "") !== descriptionSession.lastSaved
	);
}

watch(
	() => editableTask.value.description,
	() => {
		const session = descriptionSession;
		if (!isEditingDescription.value || !session) return;
		clearDescriptionAutosaveTimer();
		descriptionAutosaveTimer = setTimeout(() => {
			descriptionAutosaveTimer = null;
			if (descriptionSession === session) flushDescriptionAutosave();
		}, DESCRIPTION_AUTOSAVE_DELAY);
	}
);

function handleBeforeUnload(event) {
	if (!hasUnsavedDescription()) return;
	flushDescriptionAutosave();
	event.preventDefault();
	event.returnValue = "";
}

function startDescriptionEdit() {
	const original = editableTask.value.description || "";
	descriptionSession = { task: props.task.name, original, lastSaved: original };
	isEditingDescription.value = true;
	showMarkdownPreview.value = true;
}

async function cancelDescriptionEdit() {
	const session = descriptionSession;
	// End the session before touching the text so the change below cannot
	// schedule another autosave.
	endDescriptionSession();
	isEditingDescription.value = false;
	showMarkdownPreview.value = false;
	if (!session) return;
	editableTask.value.description = session.original;
	// Autosave may already have stored part of the draft — restore the original.
	await persistDescription(session, session.original);
}

async function saveDescription() {
	const pending = flushDescriptionAutosave();
	endDescriptionSession();
	isEditingDescription.value = false;
	await pending;
}

function getPastedImageFiles(event) {
	return Array.from(event.clipboardData?.items || [])
		.filter((item) => item.kind === "file" && item.type?.startsWith("image/"))
		.map((item) => item.getAsFile())
		.filter(Boolean);
}

function insertDescriptionMarkdown(markdown, target) {
	const currentDescription = editableTask.value.description || "";
	const start = typeof target?.selectionStart === "number" ? target.selectionStart : currentDescription.length;
	const end = typeof target?.selectionEnd === "number" ? target.selectionEnd : start;
	const prefix = currentDescription.slice(0, start);
	const suffix = currentDescription.slice(end);
	const before = prefix && !prefix.endsWith("\n") ? "\n" : "";
	const after = suffix && !suffix.startsWith("\n") ? "\n" : "";

	editableTask.value.description = `${prefix}${before}${markdown}${after}${suffix}`;
	nextTick(() => {
		const cursor = start + before.length + markdown.length;
		target?.setSelectionRange?.(cursor, cursor);
		target?.focus?.();
	});
}

async function handleDescriptionPaste(event) {
	const imageFiles = getPastedImageFiles(event);
	if (!imageFiles.length) return;

	event.preventDefault();
	isUploading.value = true;
	uploadProgress.value = 0;

	const taskName = props.task.name;

	try {
		const markdownItems = [];
		let completed = 0;
		for (const file of imageFiles) {
			const uploadedFile = await uploadTaskFile(file, {
				doctype: "Task",
				docname: taskName,
				optimize: true,
				max_width: 1920,
				max_height: 1920,
			});
			if (uploadedFile?.file_url) {
				markdownItems.push(`![${uploadedFile.file_name || file.name}](${uploadedFile.file_url})`);
			}
			completed++;
			uploadProgress.value = Math.round((completed / imageFiles.length) * 100);
		}

		if (markdownItems.length) {
			insertDescriptionMarkdown(markdownItems.join("\n"), event.target);
			await flushDescriptionAutosave();
			await fetchAttachments();
		}

		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Image added to description"),
				indicator: "green",
			});
		}
	} catch (error) {
		console.error("Pasted image upload failed:", error);
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: error?.message || translate("Failed to upload file"),
				indicator: "red",
			});
		}
	} finally {
		isUploading.value = false;
		uploadProgress.value = 0;
	}
}

function validateDates() {
	const start = editableTask.value.exp_start_date;
	const due = editableTask.value.exp_end_date;
	if (start && due && dayjs(due).isBefore(dayjs(start))) {
		dateValidationError.value = translate("Due Date cannot be before Start Date");
		return false;
	}
	dateValidationError.value = "";
	return true;
}

	async function saveField(field, value) {
		const previousValue = dateFields.has(field)
			? normalizeDateValue(props.task[field])
			: props.task[field];
		const normalizedValue = dateFields.has(field) ? normalizeDateValue(value) : value;
		if (normalizedValue === previousValue) return;

		if (field === "exp_end_date" && !validateDates()) {
			return;
		}

		isSaving.value = true;
		let previousStatus = null;
		let statusChanged = false;
		try {
			const updates = { [field]: normalizedValue };

			// Jeśli zmieniamy datę realizacji dla zadania ze statusem "Overdue"
			// i nowa data nie jest w przeszłości, zmień status na "Open"
			if (field === "exp_end_date" && props.task.status === "Overdue" && normalizedValue) {
				const today = dayjs().startOf("day");
				const newDueDate = dayjs(normalizedValue).startOf("day");

				if (!newDueDate.isBefore(today)) {
					updates.status = "Open";
					previousStatus = editableTask.value.status;
					statusChanged = true;
					editableTask.value.status = "Open";
					if (realWindow?.frappe) {
						realWindow.frappe.show_alert({
							message: translate("Status changed to Open because new due date is not in the past"),
							indicator: "blue",
						});
					}
				}
			}

			const data = await store.updateTask(props.task.name, updates);
			if (data) {
				Object.assign(editableTask.value, normalizeTaskForEdit(data));
			}
			if (realWindow?.frappe && field === "exp_end_date") {
				realWindow.frappe.show_alert({
					message: translate("Date updated successfully"),
					indicator: "green",
				});
			}
			showAutosaveFeedback();
		} catch (error) {
			// Revert on error
			editableTask.value[field] = previousValue;
			if (statusChanged) {
				editableTask.value.status = previousStatus;
			}
			if (realWindow?.frappe) {
				realWindow.frappe.show_alert({
					message: translate("Failed to update field"),
					indicator: "red",
				});
			}
		} finally {
			isSaving.value = false;
		}
	}

// Not routed through saveField: in My Tasks props.task is not refreshed after a
// save, so comparing with it would skip switching the flag back.
async function toggleBlocked(checked) {
	const previousValue = editableTask.value.is_blocked;
	const value = checked ? 1 : 0;
	editableTask.value.is_blocked = value;
	isSaving.value = true;
	try {
		const data = await store.updateTask(props.task.name, { is_blocked: value });
		if (data) {
			Object.assign(editableTask.value, normalizeTaskForEdit(data));
		}
		showAutosaveFeedback();
	} catch (error) {
		editableTask.value.is_blocked = previousValue;
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Failed to update field"),
				indicator: "red",
			});
		}
	} finally {
		isSaving.value = false;
	}
}

function showAutosaveFeedback() {
	autosaveIndicatorVisible.value = true;
	if (autosaveTimer) {
		clearTimeout(autosaveTimer);
	}
	autosaveTimer = setTimeout(() => {
		autosaveIndicatorVisible.value = false;
		autosaveTimer = null;
	}, 3000);
}

function persistSectionStates() {
	if (typeof window === "undefined") return;
	window.localStorage.setItem(COLLAPSE_KEY, JSON.stringify(sectionStates.value));
}

async function ensureTimeLogsLoaded() {
	if (timeLogsFetched.value) return;
	try {
		await loadTimelogs();
		timeLogsFetched.value = true;
	} catch (error) {
		timeLogsFetched.value = false;
		throw error;
	}
}

function toggleSection(sectionKey) {
	sectionStates.value[sectionKey] = !sectionStates.value[sectionKey];
	persistSectionStates();
	if (sectionKey === "timeLog" && sectionStates.value.timeLog) {
		ensureTimeLogsLoaded();
	}
}

function toggleStatusMenu(event) {
	event.stopPropagation();
	statusMenuOpen.value = !statusMenuOpen.value;
	if (statusMenuOpen.value) {
		priorityMenuOpen.value = false;
	}
}

function togglePriorityMenu(event) {
	event.stopPropagation();
	priorityMenuOpen.value = !priorityMenuOpen.value;
	if (priorityMenuOpen.value) {
		statusMenuOpen.value = false;
	}
}

function toggleHeaderStatusMenu(event) {
	event.stopPropagation();
	headerStatusMenuOpen.value = !headerStatusMenuOpen.value;
	if (headerStatusMenuOpen.value) {
		headerPriorityMenuOpen.value = false;
	}
}

function toggleHeaderPriorityMenu(event) {
	event.stopPropagation();
	headerPriorityMenuOpen.value = !headerPriorityMenuOpen.value;
	if (headerPriorityMenuOpen.value) {
		headerStatusMenuOpen.value = false;
	}
}

function toggleHeaderAttachments(event) {
	event.stopPropagation();
	headerAttachmentsOpen.value = !headerAttachmentsOpen.value;
}

function toggleHeaderDueDate(event) {
	event.stopPropagation();
	headerDueDateOpen.value = !headerDueDateOpen.value;
}

const headerDueDatePresets = computed(() => {
	const today = dayjs();
	const dayOfWeek = today.day(); // 0=Sun, 1=Mon..6=Sat
	const daysToNextMonday = dayOfWeek === 0 ? 1 : (8 - dayOfWeek) % 7 || 7;
	return [
		{ label: translate("Today"), date: today.format("YYYY-MM-DD") },
		{ label: translate("Tomorrow"), date: today.add(1, "day").format("YYYY-MM-DD") },
		{ label: translate("Start of next week"), date: today.add(daysToNextMonday, "day").format("YYYY-MM-DD") },
		{ label: translate("End of month"), date: today.endOf("month").format("YYYY-MM-DD") },
	];
});

async function handleStatusSelection(option) {
	const newStatus = option.value;
	const progress = Number(editableTask.value.progress) || 0;
	if (newStatus === "Completed" && progress < 100) {
		const confirmed = window.confirm(
			translate("Progress is below 100%. Set it to 100% when marking as completed?")
		);
		if (!confirmed) {
			return;
		}
		editableTask.value.progress = 100;
		await saveField("progress", 100);
	}
	editableTask.value.status = newStatus;

	const updates = { status: newStatus };
	if (newStatus === "Completed" && !editableTask.value.completed_on) {
		const today = dayjs().format("YYYY-MM-DD");
		editableTask.value.completed_on = today;
		updates.completed_on = today;
	}

	try {
		const data = await store.updateTask(props.task.name, updates);
		if (!data) {
			editableTask.value.status = props.task.status;
			if (updates.completed_on) {
				editableTask.value.completed_on = props.task.completed_on || "";
			}
			statusMenuOpen.value = false;
			return;
		}
		if (data) {
			Object.assign(editableTask.value, normalizeTaskForEdit(data));
		}
		showAutosaveFeedback();
	} catch (error) {
		editableTask.value.status = props.task.status;
		if (updates.completed_on) {
			editableTask.value.completed_on = props.task.completed_on || "";
		}
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Failed to update task"),
				indicator: "red",
			});
		}
	}
	statusMenuOpen.value = false;
}

async function handlePrioritySelection(option) {
	editableTask.value.priority = option.value;
	await saveField("priority", option.value);
	priorityMenuOpen.value = false;
}

async function cycleStatus(direction = 1) {
	setShortcutHighlight("status");
	const options = statusCycleOrder.value;
	if (!options.length) return;
	const current = editableTask.value.status;
	const index = options.indexOf(current);
	const next = options[(index + direction + options.length) % options.length];
	if (next) {
		await handleStatusSelection({ value: next });
	}
}

async function cyclePriority(direction = 1) {
	setShortcutHighlight("priority");
	const options = priorityCycleOrder.value;
	if (!options.length) return;
	const current = editableTask.value.priority;
	const index = options.indexOf(current);
	const next = options[(index + direction + options.length) % options.length];
	if (next) {
		await handlePrioritySelection({ value: next });
	}
}

function toggleDuePresets(event) {
	if (event) {
		event.stopPropagation();
	}
	showDuePresets.value = !showDuePresets.value;
}

function handleDuePresetClick(preset) {
	const date = preset.getDate().format("YYYY-MM-DD");
	editableTask.value.exp_end_date = date;
	saveField("exp_end_date", date);
	showDuePresets.value = false;
}

function setShortcutHighlight(target) {
	shortcutHighlight.value = target;
	if (shortcutHighlightTimer) {
		clearTimeout(shortcutHighlightTimer);
	}
	shortcutHighlightTimer = setTimeout(() => {
		shortcutHighlight.value = null;
		shortcutHighlightTimer = null;
	}, 1300);
}

function openTimeLogModalWithPreset({ hours = 1, autoFocus = false } = {}) {
	editingTimelog.value = null;
	timeLogModalHours.value = hours;
	timeLogModalAutoFocus.value = autoFocus;
	showTimeLogModal.value = true;
}

function openEditTimelog(log) {
	if (!log?.can_edit) {
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Only draft time entries can be updated"),
				indicator: "orange",
			});
		}
		return;
	}
	editingTimelog.value = log;
	timeLogModalAutoFocus.value = true;
	showTimeLogModal.value = true;
}

function closeTimeLogModal() {
	showTimeLogModal.value = false;
	timeLogModalAutoFocus.value = false;
	editingTimelog.value = null;
}

function focusDueField() {
	setShortcutHighlight("due");
	nextTick(() => {
		if (dueInputRef.value) {
			dueInputRef.value.focus();
			showDuePresets.value = true;
		}
	});
}

function handleActualDateBlur(field) {
	saveField(field, editableTask.value[field]);
}

function focusAssigneeField() {
	setShortcutHighlight("assignee");
	assigneeControlRef.value?.openDropdown?.();
}

function handleQuickTimeShortcut(hours) {
	setShortcutHighlight("time");
	openTimeLogModalWithPreset({ hours, autoFocus: true });
}

function shiftDueToTomorrow() {
	const newDate = dayjs().add(1, "day").format("YYYY-MM-DD");
	editableTask.value.exp_end_date = newDate;
	saveField("exp_end_date", newDate);
}

function markAsWorking() {
	const workingOption = statusOptions.value.find((opt) => opt.value === "Working");
	if (workingOption) {
		handleStatusSelection(workingOption);
	}
}

function markAsOpen() {
	const openOption = statusOptions.value.find((opt) => opt.value === "Open");
	if (openOption) {
		handleStatusSelection(openOption);
	}
}

function markAsClosed() {
	const closedOption = statusOptions.value.find((opt) => opt.value === "Completed");
	if (closedOption) {
		handleStatusSelection(closedOption);
	}
}

function handleDocumentClick(event) {
	if (
		statusMenuOpen.value &&
		statusMenuRef.value &&
		!statusMenuRef.value.contains(event.target)
	) {
		statusMenuOpen.value = false;
	}
	if (
		priorityMenuOpen.value &&
		priorityMenuRef.value &&
		!priorityMenuRef.value.contains(event.target)
	) {
		priorityMenuOpen.value = false;
	}
	if (
		headerStatusMenuOpen.value &&
		headerStatusMenuRef.value &&
		!headerStatusMenuRef.value.contains(event.target)
	) {
		headerStatusMenuOpen.value = false;
	}
	if (
		headerPriorityMenuOpen.value &&
		headerPriorityMenuRef.value &&
		!headerPriorityMenuRef.value.contains(event.target)
	) {
		headerPriorityMenuOpen.value = false;
	}
	if (
		headerAttachmentsOpen.value &&
		headerAttachmentsRef.value &&
		!headerAttachmentsRef.value.contains(event.target)
	) {
		headerAttachmentsOpen.value = false;
	}
	if (
		headerDueDateOpen.value &&
		headerDueDateRef.value &&
		!headerDueDateRef.value.contains(event.target)
	) {
		headerDueDateOpen.value = false;
	}
	if (
		showDuePresets.value &&
		duePresetsRef.value &&
		!duePresetsRef.value.contains(event.target) &&
		dueLabelRef.value &&
		!dueLabelRef.value.contains(event.target)
	) {
		showDuePresets.value = false;
	}
	if (
		showShortcutsInfo.value &&
		shortcutsInfoRef.value &&
		!shortcutsInfoRef.value.contains(event.target)
	) {
		showShortcutsInfo.value = false;
	}
}

function handleGlobalKeydown(event) {
	const key = event.key?.toLowerCase();
	const tag = event.target?.tagName;
	const isInput =
		tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.target?.isContentEditable;

	if (!isInput && key === "s" && !event.metaKey && !event.ctrlKey) {
		event.preventDefault();
		cycleStatus(1);
		return;
	}

	if (!isInput && key === "p" && !event.metaKey && !event.ctrlKey) {
		event.preventDefault();
		cyclePriority(1);
		return;
	}

	if (!isInput && key === "d" && !event.metaKey && !event.ctrlKey) {
		event.preventDefault();
		focusDueField();
		return;
	}

	if (!isInput && key === "a" && !event.metaKey && !event.ctrlKey) {
		event.preventDefault();
		focusAssigneeField();
		return;
	}

	if (!isInput && key === "t" && !event.metaKey && !event.ctrlKey) {
		event.preventDefault();
		handleQuickTimeShortcut(0.25);
		return;
	}

	if ((event.metaKey || event.ctrlKey) && key === "s") {
		event.preventDefault();
		persistAllFields();
		return;
	}

	if (!isInput && (event.metaKey || event.ctrlKey) && key === "j") {
		event.preventDefault();
		setShortcutHighlight("time");
		openTimeLogModalWithPreset({ hours: 0.5, autoFocus: true });
		return;
	}

	if ((event.metaKey || event.ctrlKey) && key === "z" && !event.shiftKey) {
		event.preventDefault();
		persistAllFields();
		return;
	}

	if (key === "escape" && showShortcutsInfo.value) {
		showShortcutsInfo.value = false;
	}
}

async function persistAllFields() {
	const fieldsToCheck = [
		"subject",
		"status",
		"priority",
		"exp_end_date",
		"exp_start_date",
		"reference_link",
		"progress",
		"description",
		"expected_time",
		"completed_on",
	];
	const updates = {};
	fieldsToCheck.forEach((field) => {
		const current = dateFields.has(field)
			? normalizeDateValue(props.task[field])
			: props.task[field];
		const rawUpdated = editableTask.value[field];
		const updated = dateFields.has(field)
			? normalizeDateValue(rawUpdated)
			: rawUpdated === ""
			? null
			: rawUpdated;
		if (updated === current) return;
		updates[field] = updated;
	});

	if (!validateDates()) {
		delete updates.exp_end_date;
	}

	if (!Object.keys(updates).length) {
		showAutosaveFeedback();
		return;
	}

	isSaving.value = true;
	try {
		const data = await store.updateTask(props.task.name, updates);
		if (data) {
			Object.assign(editableTask.value, normalizeTaskForEdit(data));
		}
		showAutosaveFeedback();
	} catch (error) {
		console.error("Failed to persist fields:", error);
	} finally {
		isSaving.value = false;
	}
}

watch(
	() => sectionStates.value,
	() => {
		persistSectionStates();
	},
	{ deep: true }
);

watch(
	() => sectionStates.value.timeLog,
	(open) => {
		if (open) {
			ensureTimeLogsLoaded();
		}
	}
);

watch(
	() => sectionStates.value.attachments,
	(open) => {
		if (open) {
			ensureAttachmentsLoaded();
		}
	}
);

watch(
	() => props.task?.name,
	() => {
		timeLogsFetched.value = false;
		attachmentsFetched.value = false;
		attachments.value = [];
		commentsFetched.value = false;
		comments.value = [];
		commentText.value = "";
		ensureTimeLogsLoaded();
		ensureAttachmentsLoaded();
		ensureCommentsLoaded();
	}
);

// Tasks of this task's project. In the project view they are the project
// store's tasks; opened from My Tasks that store holds another project (or
// none), so the project's tasks are loaded here for the parent picker.
const loadedProjectTasks = ref([]);
const usesProjectStore = computed(() => store.project?.name === props.task.project);
const projectTasks = computed(() =>
	usesProjectStore.value ? store.tasks : loadedProjectTasks.value
);

let loadedTasksProject = null;
let projectTasksRequest = 0;
async function loadProjectTasks() {
	const requestId = ++projectTasksRequest;
	const project = props.task.project;
	// Keep the current list while refreshing the same project, to avoid a flash.
	if (loadedTasksProject !== project) loadedProjectTasks.value = [];
	loadedTasksProject = project;
	if (usesProjectStore.value || !project || !realWindow?.frappe?.xcall) return;
	try {
		const data = await realWindow.frappe.xcall(
			"erpnext_projekt_hub.api.project_hub.get_project_tasks",
			{ project, apply_default_status_filter: 0 }
		);
		if (requestId === projectTasksRequest) loadedProjectTasks.value = data?.tasks || [];
	} catch (error) {
		console.error("Failed to load project tasks:", error);
	}
}

// Reloaded on every task switch too: edits made in this panel (e.g. completing
// a subtask) only reach the project store, not this snapshot.
watch(() => [props.task.name, props.task.project, usesProjectStore.value], loadProjectTasks, {
	immediate: true,
});

// Parent set by attach/detach in this panel, until the caller's task catches up.
// undefined: follow props.task; null: detached; { name, subject }: attached.
const parentOverride = ref(undefined);
watch(
	() => [props.task.name, props.task.parent_task],
	() => {
		parentOverride.value = undefined;
	}
);

const parentTaskInfo = computed(() => {
	if (parentOverride.value !== undefined) return parentOverride.value;
	const parentName = props.task.parent_task;
	if (!parentName) return null;
	const found = projectTasks.value.find((t) => t.name === parentName);
	return {
		name: parentName,
		subject: props.task.parent_subject || found?.subject || parentName,
	};
});
const isUnlinkingParent = ref(false);
const isLinkingParent = ref(false);
const selectedParentName = ref("");

// Tasks that can become the parent: same project, open, not the task itself or its descendants
const parentCandidates = computed(() => {
	const currentName = props.task.name;
	const blocked = new Set([currentName]);
	let grew = true;
	while (grew) {
		grew = false;
		for (const t of projectTasks.value) {
			if (t.parent_task && blocked.has(t.parent_task) && !blocked.has(t.name)) {
				blocked.add(t.name);
				grew = true;
			}
		}
	}
	return projectTasks.value
		.filter(
			(t) =>
				t.project === props.task.project &&
				!blocked.has(t.name) &&
				t.status !== "Completed" &&
				t.status !== "Cancelled"
		)
		.sort((a, b) => (a.subject || "").localeCompare(b.subject || ""));
});

async function linkToParent() {
	const parentName = selectedParentName.value;
	if (!parentName || isLinkingParent.value) return;
	isLinkingParent.value = true;
	// The selection may change while saving: apply the result only to this task.
	const taskName = props.task.name;
	const taskSnapshot = { ...props.task };
	try {
		const childCount = projectTasks.value.filter((t) => t.parent_task === parentName).length;
		const parent = projectTasks.value.find((t) => t.name === parentName);
		await store.reorderTask(taskName, parentName, childCount);
		const stillSelected = props.task.name === taskName;
		if (stillSelected) {
			parentOverride.value = { name: parentName, subject: parent?.subject || parentName };
		}
		const updated =
			stillSelected && usesProjectStore.value && store.tasks.find((t) => t.name === taskName);
		if (updated) {
			store.selectTask({
				...taskSnapshot,
				...updated,
				parent_task: parentName,
				parent_subject: parent?.subject || parentName,
			});
		}
		selectedParentName.value = "";
		realWindow?.frappe?.show_alert?.({
			message: translate("Task attached to parent"),
			indicator: "green",
		});
	} catch (error) {
		console.error("Failed to attach task to parent:", error);
		realWindow?.frappe?.show_alert?.({
			message: translate("Could not attach task to parent"),
			indicator: "red",
		});
	} finally {
		isLinkingParent.value = false;
	}
}

async function unlinkFromParent() {
	const parent = parentTaskInfo.value;
	if (!parent || isUnlinkingParent.value) return;
	const message = translate("Detach this task from parent task {0}? It will become a top-level task.").replace(
		"{0}",
		parent.subject
	);
	if (!realWindow?.confirm(message)) return;

	isUnlinkingParent.value = true;
	// The selection may change while saving: apply the result only to this task.
	const taskName = props.task.name;
	const taskSnapshot = { ...props.task };
	try {
		const topLevelCount = projectTasks.value.filter(
			(t) => !t.parent_task && t.project === taskSnapshot.project && t.name !== taskName
		).length;
		await store.reorderTask(taskName, null, topLevelCount);
		const stillSelected = props.task.name === taskName;
		if (stillSelected) parentOverride.value = null;
		const updated =
			stillSelected && usesProjectStore.value && store.tasks.find((t) => t.name === taskName);
		if (updated) {
			store.selectTask({ ...taskSnapshot, ...updated, parent_task: null, parent_subject: null });
		}
		realWindow?.frappe?.show_alert?.({
			message: translate("Task detached from parent"),
			indicator: "green",
		});
	} catch (error) {
		console.error("Failed to detach task from parent:", error);
		realWindow?.frappe?.show_alert?.({
			message: translate("Could not detach task from parent"),
			indicator: "red",
		});
	} finally {
		isUnlinkingParent.value = false;
	}
}

// Opens another task (parent or subtask) in this panel. A pending load is
// dropped when a newer one starts, the shown task changes or the panel closes,
// so a late response cannot reopen the panel or override a newer choice.
let navigationRequest = 0;
watch(
	() => props.task.name,
	() => {
		navigationRequest++;
	}
);
onUnmounted(() => {
	navigationRequest++;
});

async function openTaskByName(taskName) {
	if (!taskName) return;
	const requestId = ++navigationRequest;
	const select = props.selectTask || store.selectTask;
	const found = usesProjectStore.value && store.tasks.find((t) => t.name === taskName);
	if (found) {
		select(found);
		return;
	}
	try {
		const detail = await store.fetchTaskDetail(taskName);
		if (detail && requestId === navigationRequest) select(detail);
	} catch (error) {
		if (requestId !== navigationRequest) return;
		realWindow?.frappe?.show_alert?.({ message: translate("Could not open task"), indicator: "red" });
	}
}

function navigateToParent() {
	return openTaskByName(parentTaskInfo.value?.name);
}

function openTimesheetInDesk(log) {
	if (!log?.timesheet_name) return;
	realWindow?.open(`/app/timesheet/${encodeURIComponent(log.timesheet_name)}`, "_blank", "noopener,noreferrer");
}

function openInDesk() {
	realWindow?.open(`/app/task/${props.task.name}`, "_blank");
}

function toggleFullscreen() {
	isFullscreen.value = !isFullscreen.value;
}

async function handleAddAssignee(user) {
	await store.assignTask(props.task.name, user, "add");
}

async function handleRemoveAssignee(user) {
	await store.assignTask(props.task.name, user, "remove");
}

onMounted(() => {
	store.fetchUsers();
	store.fetchAllProjects();
	document.addEventListener("click", handleDocumentClick);
	document.addEventListener("keydown", handleGlobalKeydown);
	window.addEventListener("beforeunload", handleBeforeUnload);
	if (sectionStates.value.timeLog) {
		ensureTimeLogsLoaded();
	}
	if (sectionStates.value.attachments) {
		ensureAttachmentsLoaded();
	}
});

	onUnmounted(() => {
		document.removeEventListener("click", handleDocumentClick);
		document.removeEventListener("keydown", handleGlobalKeydown);
		window.removeEventListener("beforeunload", handleBeforeUnload);
		if (descriptionSession) {
			flushDescriptionAutosave();
			endDescriptionSession();
		}
		if (autosaveTimer) {
			clearTimeout(autosaveTimer);
		}
		if (shortcutHighlightTimer) {
			clearTimeout(shortcutHighlightTimer);
			shortcutHighlightTimer = null;
		}
});

const currentTimelogs = computed(() => {
	return store.taskTimelogs[props.task.name] || { timelogs: [], total_hours: 0 };
});

async function loadTimelogs() {
	timelogsLoading.value = true;
	try {
		await store.fetchTaskTimelogs(props.task.name);
		return true;
	} catch (error) {
		console.error("Failed to load timelogs:", error);
		throw error;
	} finally {
		timelogsLoading.value = false;
	}
}

async function handleTimeLogSave(timelogData) {
	if (timelogData.timelog_name) {
		await handleTimeLogUpdate(timelogData);
		return;
	}
	try {
		await store.createTimelog(timelogData);
		closeTimeLogModal();
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: "Time log saved successfully",
				indicator: "green",
			});
		}
	} catch (error) {
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({ message: "Failed to save time log", indicator: "red" });
		}
	}
}

async function handleTimeLogUpdate({ timelog_name, task, ...updates }) {
	try {
		await store.updateTimelog(timelog_name, updates, props.task.name);
		closeTimeLogModal();
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({ message: translate("Time entry updated"), indicator: "green" });
		}
	} catch (error) {
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({ message: translate("Failed to update time entry"), indicator: "red" });
		}
	}
}

async function deleteSubtask(childName) {
	if (!confirm(translate("Are you sure you want to delete this subtask?"))) return;
	try {
		await store.deleteTask(childName);
		if (!usesProjectStore.value) {
			loadedProjectTasks.value = loadedProjectTasks.value.filter((t) => t.name !== childName);
		}
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({ message: translate("Subtask deleted"), indicator: "green" });
		}
	} catch (error) {
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({ message: translate("Failed to delete subtask"), indicator: "red" });
		}
	}
}

async function handleDeleteTimelog(timelogName) {
	if (!confirm("Are you sure you want to delete this time log?")) return;

	try {
		await store.deleteTimelog(timelogName, props.task.name);
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({ message: "Time log deleted", indicator: "green" });
		}
	} catch (error) {
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: "Failed to delete time log",
				indicator: "red",
			});
		}
	}
}

function formatDate(dateStr) {
	if (!dateStr) return "";
	const date = new Date(dateStr);
	return date.toLocaleString("pl-PL", {
		day: "2-digit",
		month: "2-digit",
		year: "numeric",
		hour: "2-digit",
		minute: "2-digit",
	});
}

function formatDateTime(dateStr) {
	if (!dateStr) return "";
	return dayjs(dateStr).format("YYYY-MM-DD HH:mm");
}

async function handleSubtaskCreated() {
	showSubtaskInput.value = false;
	if (!usesProjectStore.value) {
		// Opened outside the project view: reload this project's tasks only.
		await loadProjectTasks();
		return;
	}
	// Refresh tasks and re-select current task to update children
	await store.fetchTasks(props.task.project);
	// Find updated task in store and re-select it
	const updatedTask = store.taskTree.find((t) => t.name === props.task.name);
	if (updatedTask) {
		store.selectTask(updatedTask);
	}
}

// ── Attachments ──────────────────────────────────────────────

function getCsrfToken() {
	if (realWindow?.frappe?.csrf_token && realWindow.frappe.csrf_token !== "None") {
		return realWindow.frappe.csrf_token;
	}
	if (realWindow?.csrf_token && realWindow.csrf_token !== "{{ csrf_token }}") {
		return realWindow.csrf_token;
	}
	return "";
}

async function attachmentApiCall(method, params = {}) {
	const formData = new FormData();
	Object.entries(params).forEach(([key, value]) => {
		if (value !== null && value !== undefined) {
			formData.append(key, value);
		}
	});
	const response = await fetch(`/api/method/${method}`, {
		method: "POST",
		headers: { "X-Frappe-CSRF-Token": getCsrfToken() },
		body: formData,
	});
	const data = await response.json();
	if (data.exc) throw new Error(data._server_messages || "API error");
	return data.message;
}

async function fetchAttachments() {
	attachmentsLoading.value = true;
	try {
		attachments.value = await attachmentApiCall(
			"erpnext_projekt_hub.api.project_hub.get_task_attachments",
			{ task_name: props.task.name }
		);
	} catch (error) {
		console.error("Failed to load attachments:", error);
	} finally {
		attachmentsLoading.value = false;
	}
}

function stripHtml(html) {
	if (!html) return "";
	return String(html).replace(/<[^>]*>/g, " ").replace(/\s+/g, " ").trim();
}

function handleCommentChange(value) {
	commentText.value = value || "";
}

function isCommentAttachmentDrag(event) {
	const types = event.dataTransfer?.types;

	return types?.includes("Files") || types?.includes(ATTACHMENT_TYPE);
}

function getAttachmentUrl(file) {
	if (typeof file?.file_url !== "string") {
		throw new Error("Invalid attachment URL");
	}

	const url = new URL(file.file_url, realWindow.location.origin);

	if (url.origin !== realWindow.location.origin) {
		throw new Error("External attachment URL");
	}

	if (!url.pathname.startsWith("/files/") && !url.pathname.startsWith("/private/files/")) {
		throw new Error("Invalid attachment path");
	}

	return url.pathname + url.search + url.hash;
}

function attachmentMarkup(file) {
	const url = escapeHtml(getAttachmentUrl(file));
	const name = escapeHtml(file.file_name || translate("Attachment"));

	return isImageFile(file)
		? `<img src="${url}" alt="${name}">`
		: `<a href="${url}" target="_blank" rel="noopener noreferrer">${name}</a>`;
}

function insertCommentAttachment(file) {
	const markup = attachmentMarkup(file);
	const editor = commentEditorRef.value?.editor;

	if (editor) {
		editor.commands.insertContent(markup);
		commentText.value = editor.getHTML();
		return;
	}

	commentText.value += markup;
}

async function findMatchingTaskAttachment(file) {
	const match = attachments.value.some(
		(attachment) =>
			attachment.file_name === file.name && Number(attachment.file_size) === file.size,
	);

	if (!match) return null;

	return attachmentApiCall("erpnext_projekt_hub.api.project_hub.find_matching_task_attachment", {
		task_name: props.task.name,
		file,
	});
}

function isMissingTaskAttachment(url) {
	// Attachments are loaded lazily; until they are, we cannot tell what's missing.
	if (!url || !attachmentsFetched.value || attachmentsLoading.value) return false;

	let pathname;

	try {
		const parsed = new URL(url, realWindow.location.origin);

		if (parsed.origin !== realWindow.location.origin) return false;

		pathname = parsed.pathname;
	} catch {
		return false;
	}

	if (!pathname.startsWith("/files/") && !pathname.startsWith("/private/files/")) {
		return false;
	}

	return !attachments.value.some((attachment) => {
		try {
			const attached = new URL(attachment.file_url, realWindow.location.origin);

			return (
				attached.origin === realWindow.location.origin && attached.pathname === pathname
			);
		} catch {
			return false;
		}
	});
}

function renderCommentContent(content) {
	if (!realWindow?.DOMParser) return content;

	const document = new realWindow.DOMParser().parseFromString(content || "", "text/html");

	for (const element of document.querySelectorAll("img[src], a[href]")) {
		const attribute = element.tagName === "IMG" ? "src" : "href";

		if (isMissingTaskAttachment(element.getAttribute(attribute))) {
			element.replaceWith(document.createTextNode(translate("[File not found]")));
		}
	}

	return document.body.innerHTML;
}

function handleCommentAttachmentError(event) {
	const image = event.target;

	if (image?.tagName !== "IMG") return;

	image.replaceWith(image.ownerDocument.createTextNode(translate("[File not found]")));
}

function handleCommentDragOver(event) {
	if (!isCommentAttachmentDrag(event)) return;

	event.preventDefault();
	event.stopPropagation();
	event.dataTransfer.dropEffect = "copy";
	isCommentDragOver.value = true;
}

function handleCommentDragLeave(event) {
	if (!event.currentTarget.contains(event.relatedTarget)) {
		isCommentDragOver.value = false;
	}
}

async function handleCommentDrop(event) {
	if (!isCommentAttachmentDrag(event)) return;

	event.preventDefault();
	event.stopPropagation();
	isCommentDragOver.value = false;

	const attachmentData = event.dataTransfer.getData(ATTACHMENT_TYPE);

	if (attachmentData) {
		try {
			const attachment = JSON.parse(attachmentData);
			if (attachment?.file_url) {
				insertCommentAttachment(attachment);
			}
		} catch (error) {
			console.error("Failed to insert attachment:", error);
			realWindow?.frappe?.show_alert({
				message: translate("Failed to insert attachment"),
				indicator: "red",
			});
		}
		return;
	}

	if (commentAttachmentUploading.value) return;

	const files = event.dataTransfer.files;
	if (!files.length) return;

	commentAttachmentUploading.value = true;

	try {
		for (const file of files) {
			const isImage = file.type.startsWith("image/");
			const options = {
				doctype: "Task",
				docname: props.task.name,
				optimize: isImage,
			};

			if (isImage) {
				options.max_width = 1920;
				options.max_height = 1920;
			}

			let attachment;

			try {
				attachment = await findMatchingTaskAttachment(file);

				if (!attachment) {
					attachment = await uploadTaskFile(file, options);
				}
			} catch (error) {
				console.error("Failed to upload attachment:", error);

				realWindow?.frappe?.show_alert({
					message: error?.message || translate("Failed to upload file"),
					indicator: "red",
				});

				continue;
			}

			try {
				insertCommentAttachment(attachment);
			} catch (error) {
				console.error("Failed to insert attachment:", error);

				realWindow?.frappe?.show_alert({
					message: translate("Failed to insert attachment"),
					indicator: "red",
				});
			}
		}
	} finally {
		try {
			await fetchAttachments();
		} catch (error) {
			console.error("Failed to refresh attachments:", error);
		}

		commentAttachmentUploading.value = false;
	}
}

async function fetchComments() {
	commentsLoading.value = true;
	try {
		comments.value = await attachmentApiCall(
			"erpnext_projekt_hub.api.project_hub.get_task_comments",
			{ task_name: props.task.name }
		);
	} catch (error) {
		console.error("Failed to load comments:", error);
	} finally {
		commentsLoading.value = false;
	}
}

async function fetchCommentMentions() {
	try {
		const mentions = (await attachmentApiCall(
			"erpnext_projekt_hub.api.project_hub.get_mention_options"
		)) || [];
		commentMentions.value = mentions.map((mention) => ({
			id: mention.id,
			label: mention.value,
			value: mention.id,
		}));
	} catch (error) {
		console.error("Failed to load comment mentions:", error);
		commentMentions.value = [];
	}
}

function ensureCommentsLoaded() {
	if (!commentsFetched.value) {
		commentsFetched.value = true;
		fetchComments();
	}
}

function ensureAttachmentsLoaded() {
	if (!attachmentsFetched.value) {
		attachmentsFetched.value = true;
		fetchAttachments();
	}
}

function isImageFile(file) {
	return /^(jpg|jpeg|png|gif|webp|svg|bmp)$/i.test(
		file.file_type || file.type?.replace(/^image\//i, "") || "",
	);
}

function handleAttachmentDragStart(event, file) {
	event.dataTransfer.effectAllowed = "copy";
	event.dataTransfer.setData(
		"application/x-projekt-hub-attachment",
		JSON.stringify({
			file_name: file.file_name,
			file_type: file.file_type,
			file_url: file.file_url,
		}),
	);
	event.dataTransfer.setData("text/plain", file.file_name || "");
}

function formatFileSize(bytes) {
	if (!bytes) return "";
	if (bytes < 1024) return bytes + " B";
	if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
	return (bytes / (1024 * 1024)).toFixed(1) + " MB";
}

function triggerFileInput() {
	fileInputRef.value?.click();
}

async function handleFileSelect(event) {
	const files = event.target.files;
	if (!files?.length) return;
	await uploadFiles(files);
	event.target.value = "";
}

function handleDragOver(event) {
	event.preventDefault();
	isDragOver.value = true;
}

function handleDragLeave() {
	isDragOver.value = false;
}

async function handleDrop(event) {
	event.preventDefault();
	isDragOver.value = false;
	const files = event.dataTransfer?.files;
	if (!files?.length) return;
	await uploadFiles(files);
}

async function uploadFiles(files) {
	isUploading.value = true;
	uploadProgress.value = 0;
	const total = files.length;
	let completed = 0;

	try {
		for (const file of files) {
			const isImage = file?.type?.startsWith("image/");
			await uploadTaskFile(file, {
				doctype: "Task",
				docname: props.task.name,
				optimize: isImage,
				...(isImage ? { max_width: 1920, max_height: 1920 } : {}),
			});
			completed++;
			uploadProgress.value = Math.round((completed / total) * 100);
		}

		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: total === 1 ? "Plik dodany" : `Dodano ${total} plików`,
				indicator: "green",
			});
		}

		await fetchAttachments();
	} catch (error) {
		console.error("Upload failed:", error);
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: error?.message || "Nie udało się przesłać pliku",
				indicator: "red",
			});
		}
	} finally {
		isUploading.value = false;
		uploadProgress.value = 0;
	}
}

function uploadTaskFile(file, options = {}) {
	return new Promise((resolve, reject) => {
		const xhr = new XMLHttpRequest();
		const formData = new FormData();

		formData.append("file", file, file.name);
		formData.append("doctype", options.doctype || "Task");
		formData.append("docname", options.docname || props.task.name);
		formData.append("is_private", options.is_private ? "1" : "0");
		formData.append("folder", options.folder || "Home");

		if (options.optimize) {
			formData.append("optimize", "1");
			if (options.max_width) {
				formData.append("max_width", String(options.max_width));
			}
			if (options.max_height) {
				formData.append("max_height", String(options.max_height));
			}
		}

		xhr.upload.addEventListener("progress", (event) => {
			if (!event.lengthComputable) return;
			const fileProgress = Math.round((event.loaded / event.total) * 100);
			uploadProgress.value = Math.max(uploadProgress.value, fileProgress);
		});

		xhr.onreadystatechange = () => {
			if (xhr.readyState !== XMLHttpRequest.DONE) return;

			let response = null;
			try {
				response = JSON.parse(xhr.responseText);
			} catch (error) {
				response = null;
			}

			if (xhr.status >= 200 && xhr.status < 300) {
				resolve(response?.message || response);
				return;
			}

			const serverMessages = response?._server_messages
				? (() => {
						try {
							return JSON.parse(response._server_messages)
								.map((message) => {
									try {
										return JSON.parse(message).message;
									} catch (error) {
										return message;
									}
								})
								.filter(Boolean);
						} catch (error) {
							return [];
						}
				  })()
				: [];

			const message =
				serverMessages.join("\n") ||
				response?._error_message ||
				response?.message ||
				translate("Failed to upload file");

			reject(new Error(message));
		};

		xhr.open("POST", "/api/method/upload_file", true);
		xhr.setRequestHeader("Accept", "application/json");

		const csrfToken = getCsrfToken();
		if (csrfToken) {
			xhr.setRequestHeader("X-Frappe-CSRF-Token", csrfToken);
		}

		xhr.send(formData);
	});
}

// The editor shows a base64 preview of a pasted image until its upload resolves.
// Frappe strips data: URIs when it sanitizes a comment, so sending that preview
// would store an image tag with no source at all.
function hasPendingImageUpload(html) {
	return /<img[^>]+src=["']data:/i.test(html);
}

async function uploadCommentImage(file) {
	const uploadedFile = await uploadTaskFile(file, {
		doctype: "Task",
		docname: props.task.name,
		optimize: true,
		max_width: 1920,
		max_height: 1920,
	});
	await fetchAttachments();
	return uploadedFile;
}

async function submitComment() {
	const editor = commentEditorRef.value?.editor;
	const content = editor?.getHTML?.().trim?.() || commentText.value.trim();
	if (!content || commentSubmitting.value) return;

	if (hasPendingImageUpload(content)) {
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate(
					"The image is not uploaded yet. Wait for it to finish, or remove it from the comment."
				),
				indicator: "orange",
			});
		}
		return;
	}

	commentSubmitting.value = true;
	try {
		await attachmentApiCall("erpnext_projekt_hub.api.project_hub.add_task_comment", {
			task_name: props.task.name,
			content,
		});
		commentText.value = "";
		if (editor?.commands?.setContent) {
			editor.commands.setContent("");
		}
		await fetchComments();
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: translate("Comment added"),
				indicator: "green",
			});
		}
	} catch (error) {
		console.error("Failed to add comment:", error);
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: error?.message || translate("Failed to add comment"),
				indicator: "red",
			});
		}
	} finally {
		commentSubmitting.value = false;
	}
}

async function deleteAttachment(fileName) {
	if (!confirm(translate("Are you sure you want to delete this attachment?"))) return;

	try {
		await attachmentApiCall(
			"erpnext_projekt_hub.api.project_hub.delete_task_attachment",
			{ file_name: fileName }
		);
		attachments.value = attachments.value.filter((f) => f.name !== fileName);
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({ message: "Załącznik usunięty", indicator: "green" });
		}
	} catch (error) {
		console.error("Failed to delete attachment:", error);
		if (realWindow?.frappe) {
			realWindow.frappe.show_alert({
				message: "Nie udało się usunąć załącznika",
				indicator: "red",
			});
		}
	}
}
</script>

<template>
	<aside
		:class="[
			'w-full bg-white border-l border-gray-200 flex flex-col flex-shrink-0 overflow-hidden',
			isFullscreen ? 'max-w-full md:min-w-full' : 'max-w-full sm:max-w-[640px] xl:min-w-[1120px]',
		]"
	>
		<header class="sticky top-0 z-30 border-b border-gray-200 bg-white/95 backdrop-blur">
			<div class="px-4 py-4">
				<div class="flex items-start justify-between gap-4">
					<div class="min-w-0 flex-1">
						<div class="flex flex-wrap items-center gap-2 text-xs text-gray-500">
							<template v-if="parentTaskInfo">
								<button
									type="button"
									class="inline-flex items-center gap-1 rounded px-1 py-0.5 text-gray-500 hover:bg-gray-100 hover:text-gray-800 transition-colors"
									@click="navigateToParent"
									:title="parentTaskInfo.name"
								>
									{{ parentTaskInfo?.subject }}
								</button>
								<ChevronRight class="w-3 h-3 text-gray-400 shrink-0" />
							</template>
							<span class="font-semibold text-gray-700">{{ task.name }}</span>
							<span v-if="task.project">{{ task.project }}</span>
							<div class="relative" ref="headerDueDateRef">
								<button
									type="button"
									@click="toggleHeaderDueDate"
									:class="[
										'inline-flex items-center gap-1 rounded hover:bg-gray-100 px-1.5 py-0.5 transition-colors',
										editableTask.is_overdue ? 'text-red-600 font-medium' : 'text-gray-500'
									]"
								>
									<Calendar class="w-3 h-3" />
									<span v-if="editableTask.exp_end_date">{{ dayjs(editableTask.exp_end_date).format('DD.MM.YYYY') }}</span>
									<span v-else class="text-gray-400">{{ translate("Due date") }}</span>
								</button>
								<Transition name="menu-fade">
									<div
										v-if="headerDueDateOpen"
										class="absolute left-0 top-full z-40 mt-1 w-52 rounded-xl border border-gray-200 bg-white p-1.5 shadow-lg"
									>
										<button
											v-for="preset in headerDueDatePresets"
											:key="preset.label"
											type="button"
											class="flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm text-gray-700 hover:bg-gray-50 transition-colors"
											@click="editableTask.exp_end_date = preset.date; saveField('exp_end_date', preset.date); headerDueDateOpen = false"
										>
											<span>{{ preset.label }}</span>
											<span class="text-xs text-gray-400">{{ dayjs(preset.date).format('DD.MM') }}</span>
										</button>
									</div>
								</Transition>
							</div>
							<span v-if="editableTask.is_overdue" class="inline-flex items-center rounded-full bg-red-50 px-2 py-0.5 font-medium text-red-700">
								{{ translate("Overdue") }}
							</span>
						</div>
						<input
							v-model="editableTask.subject"
							type="text"
							class="mt-1 w-full border-0 bg-transparent p-0 text-2xl font-semibold text-gray-900 placeholder:text-gray-400 focus:ring-0"
							:placeholder="translate('Task title')"
							@blur="saveField('subject', editableTask.subject)"
						/>
						<div class="mt-3 flex flex-wrap items-center gap-2">
							<div class="relative" ref="headerStatusMenuRef">
								<button
									type="button"
									class="inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-semibold transition-colors"
									:class="[currentStatusPalette.bg, currentStatusPalette.text]"
									@click="toggleHeaderStatusMenu"
								>
									<component :is="currentStatusPalette.icon" class="w-3.5 h-3.5" />
									{{ currentStatusPalette.label }}
								</button>
								<Transition name="menu-fade">
									<div
										v-if="headerStatusMenuOpen"
										class="absolute left-0 top-full z-40 mt-2 w-44 rounded-xl border border-gray-200 bg-white p-2 shadow-lg"
									>
										<button
											v-for="opt in statusOptions"
											:key="opt.value"
											type="button"
											class="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm transition-colors hover:bg-gray-50"
											:class="editableTask.status === opt.value ? 'bg-gray-50 text-gray-900 font-medium' : 'text-gray-600'"
											@click="handleStatusSelection(opt); headerStatusMenuOpen = false"
										>
											<component :is="opt.palette.icon" class="h-4 w-4" />
											{{ opt.palette.label }}
										</button>
									</div>
								</Transition>
							</div>
							<div class="relative" ref="headerPriorityMenuRef">
								<button
									type="button"
									class="inline-flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-semibold transition-colors"
									:class="[currentPriorityPalette.bg, currentPriorityPalette.text]"
									@click="toggleHeaderPriorityMenu"
								>
									<Flag class="w-3.5 h-3.5" />
									{{ currentPriorityPalette.label }}
								</button>
								<Transition name="menu-fade">
									<div
										v-if="headerPriorityMenuOpen"
										class="absolute left-0 top-full z-40 mt-2 w-36 rounded-xl border border-gray-200 bg-white p-2 shadow-lg"
									>
										<button
											v-for="opt in priorityOptions"
											:key="opt.value"
											type="button"
											class="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm transition-colors hover:bg-gray-50"
											:class="editableTask.priority === opt.value ? opt.palette.text + ' font-medium' : 'text-gray-600'"
											@click="handlePrioritySelection(opt); headerPriorityMenuOpen = false"
										>
											<Flag class="h-4 w-4" />
											{{ opt.palette.label }}
										</button>
									</div>
								</Transition>
							</div>
							<label
								class="inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium cursor-pointer select-none transition-colors"
								:class="
									editableTask.is_blocked
										? 'border-red-200 bg-red-50 text-red-700'
										: 'border-gray-200 bg-white text-gray-600 hover:bg-gray-50'
								"
								:title="translate('Mark as blocked')"
							>
								<input
									type="checkbox"
									class="h-3.5 w-3.5 rounded border-gray-300 text-red-600 focus:ring-red-500"
									:checked="Boolean(editableTask.is_blocked)"
									:disabled="isSaving"
									@change="toggleBlocked($event.target.checked)"
								/>
								<Lock class="w-3.5 h-3.5" />
								{{ translate("Blocked") }}
							</label>
							<span
								v-if="currentMilestoneName"
								class="inline-flex items-center gap-1.5 rounded-full border border-purple-200 bg-purple-50 px-3 py-1.5 text-xs font-medium text-purple-700"
							>
								<Diamond class="w-3.5 h-3.5" />
								{{ currentMilestoneName }}
							</span>
							<button
								type="button"
								class="inline-flex items-center gap-1 rounded-full border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50"
								@click="focusAssigneeField"
							>
								<User class="w-3.5 h-3.5" />
								{{ translate("Assignee") }}
							</button>
							<button
								type="button"
								class="inline-flex items-center gap-1 rounded-full border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50"
								@click="focusDueField"
							>
								<Calendar class="w-3.5 h-3.5" />
								{{ translate("Due date") }}
							</button>
							<div class="relative" ref="shortcutsInfoRef">
								<button
									type="button"
									class="inline-flex items-center gap-1 rounded-full border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-600 hover:bg-gray-50"
									@click="showShortcutsInfo = !showShortcutsInfo"
								>
									<Info class="w-3.5 h-3.5" />
									{{ translate("Shortcuts") }}
								</button>
								<Transition name="menu-fade">
									<div
										v-if="showShortcutsInfo"
										class="absolute left-0 top-full z-40 mt-2 w-72 rounded-2xl border border-gray-200 bg-white p-4 text-xs text-gray-700 shadow-xl"
									>
										<div class="mb-3 flex items-center justify-between">
											<div class="font-semibold text-gray-900">{{ translate("Keyboard shortcuts") }}</div>
											<button type="button" class="text-gray-400 hover:text-gray-600" @click="showShortcutsInfo = false">
												<X class="h-3.5 w-3.5" />
											</button>
										</div>
										<div class="space-y-2">
											<div class="flex items-center justify-between gap-3">
												<span>{{ translate("Cycle status") }}</span>
												<kbd class="rounded border border-gray-300 bg-gray-50 px-1.5 py-0.5 font-semibold uppercase">S</kbd>
											</div>
											<div class="flex items-center justify-between gap-3">
												<span>{{ translate("Cycle priority") }}</span>
												<kbd class="rounded border border-gray-300 bg-gray-50 px-1.5 py-0.5 font-semibold uppercase">P</kbd>
											</div>
											<div class="flex items-center justify-between gap-3">
												<span>{{ translate("Focus due date") }}</span>
												<kbd class="rounded border border-gray-300 bg-gray-50 px-1.5 py-0.5 font-semibold uppercase">D</kbd>
											</div>
											<div class="flex items-center justify-between gap-3">
												<span>{{ translate("Open assignee") }}</span>
												<kbd class="rounded border border-gray-300 bg-gray-50 px-1.5 py-0.5 font-semibold uppercase">A</kbd>
											</div>
											<div class="flex items-center justify-between gap-3">
												<span>{{ translate("Add time log") }}</span>
												<kbd class="rounded border border-gray-300 bg-gray-50 px-1.5 py-0.5 font-semibold uppercase">T</kbd>
											</div>
											<div class="flex items-center justify-between gap-3">
												<span>{{ translate("Add 30m entry") }}</span>
												<kbd class="rounded border border-gray-300 bg-gray-50 px-1.5 py-0.5 font-semibold uppercase">Ctrl+J</kbd>
											</div>
										</div>
									</div>
								</Transition>
							</div>
						</div>
					</div>

					<div class="flex items-center gap-2 shrink-0">
						<!-- Attachments button -->
						<div class="relative" ref="headerAttachmentsRef">
							<button
								type="button"
								class="relative rounded-md border border-gray-200 bg-white p-2 text-gray-500 hover:bg-gray-50 hover:text-gray-700"
								@click="toggleHeaderAttachments"
								:title="translate('Attachments')"
							>
								<Paperclip class="w-4 h-4" />
								<span
									v-if="attachments.length > 0"
									class="absolute -top-1.5 -right-1.5 min-w-[16px] h-4 px-1 rounded-full bg-blue-600 text-white text-[10px] font-bold flex items-center justify-center leading-none"
								>{{ attachments.length }}</span>
							</button>
							<Transition name="menu-fade">
								<div
									v-if="headerAttachmentsOpen"
									class="absolute right-0 top-full z-50 mt-2 w-80 rounded-2xl border border-gray-200 bg-white shadow-xl overflow-hidden"
									@dragover.prevent="isDragOver = true"
									@dragleave="isDragOver = false"
									@drop.prevent="isDragOver = false; handleDrop($event)"
								>
									<div class="flex items-center justify-between px-4 py-3 border-b border-gray-100">
										<span class="text-sm font-semibold text-gray-800">{{ translate("Attachments") }}</span>
										<button
											type="button"
											@click.stop="triggerFileInput"
											:disabled="isUploading"
											class="inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-2.5 py-1.5 text-xs font-medium text-blue-600 hover:bg-blue-50 disabled:opacity-50"
										>
											<Upload class="h-3.5 w-3.5" />
											{{ translate("Add file") }}
										</button>
										<input
											ref="fileInputRef"
											type="file"
											accept="image/*,.pdf,.doc,.docx,.xls,.xlsx,.txt,.csv"
											multiple
											class="hidden"
											@change="handleFileSelect"
										/>
									</div>
									<div class="p-3 max-h-80 overflow-y-auto">
										<div v-if="isUploading" class="space-y-1 mb-3">
											<div class="h-1.5 overflow-hidden rounded-full bg-gray-100">
												<div class="h-full rounded-full bg-blue-500 transition-all" :style="{ width: uploadProgress + '%' }"></div>
											</div>
											<p class="text-center text-xs text-gray-500">{{ translate("Uploading") }}... {{ uploadProgress }}%</p>
										</div>
										<div v-if="attachmentsLoading" class="py-6 text-center">
											<div class="mx-auto h-5 w-5 animate-spin rounded-full border-b-2 border-blue-600"></div>
										</div>
										<div v-else-if="attachments.length === 0 && !isDragOver" class="py-6 text-center text-sm text-gray-400">
											{{ translate("No attachments yet") }}
										</div>
										<div v-else class="grid grid-cols-3 gap-2">
											<div
												v-for="file in attachments"
												:key="file.name"
												draggable="true"
												class="group relative cursor-grab overflow-hidden rounded-xl border border-gray-200 bg-gray-50 active:cursor-grabbing"
												@click="realWindow?.open(file.file_url, '_blank')"
												@dragstart="handleAttachmentDragStart($event, file)"
											>
												<div v-if="isImageFile(file)" class="aspect-square">
													<img :src="file.file_url" :alt="file.file_name" class="h-full w-full object-cover" loading="lazy" />
												</div>
												<div v-else class="aspect-square flex flex-col items-center justify-center p-2">
													<FileText class="mb-1 h-6 w-6 text-gray-400" />
													<span class="w-full truncate text-center text-[9px] text-gray-500">{{ file.file_name }}</span>
												</div>
												<div class="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/60 to-transparent p-1 opacity-0 transition-opacity group-hover:opacity-100">
													<p class="truncate text-[9px] text-white">{{ file.file_name }}</p>
												</div>
												<button
													type="button"
													@click.stop="deleteAttachment(file.name)"
													class="hub-tap absolute right-0.5 top-0.5 rounded-full bg-white/90 p-0.5 text-gray-500 opacity-0 shadow-sm transition-opacity group-hover:opacity-100 hover:bg-red-100 hover:text-red-600"
													:title="translate('Delete attachment')"
												>
													<Trash2 class="h-2.5 w-2.5" />
												</button>
											</div>
										</div>
										<div v-if="isDragOver" class="mt-2 rounded-xl border-2 border-dashed border-blue-400 bg-blue-50 px-4 py-4 text-center text-sm text-blue-700">
											{{ translate("Drop files here") }}
										</div>
									</div>
								</div>
							</Transition>
						</div>

						<button
							v-if="!isTouchDevice"
							type="button"
							class="rounded-md border border-gray-200 bg-white p-2 text-gray-500 hover:bg-gray-50 hover:text-gray-700"
							@click="toggleFullscreen"
							:title="isFullscreen ? translate('Exit fullscreen') : translate('Fullscreen')"
						>
							<component :is="isFullscreen ? Minimize2 : Maximize2" class="w-4 h-4" />
						</button>
						<button
							type="button"
							class="rounded-md border border-gray-200 bg-white p-2 text-gray-500 hover:bg-gray-50 hover:text-gray-700"
							@click="openInDesk"
							:title="translate('Open full window')"
						>
							<ExternalLink class="w-4 h-4" />
						</button>
						<button
							type="button"
							class="rounded-md border border-gray-200 bg-white p-2 text-gray-500 hover:bg-gray-50"
							@click="emit('close')"
							:title="translate('Close')"
						>
							<X class="w-5 h-5" />
						</button>
					</div>
				</div>
			</div>
		</header>

		<div class="flex-1 overflow-y-auto bg-gray-50">
			<div class="px-4 py-4">
				<div class="grid gap-6 lg:grid-cols-[minmax(0,1fr)_340px]">
					<div class="min-w-0 space-y-6">
						<section class="rounded-2xl border border-gray-200 bg-white shadow-sm">
							<div class="flex items-center justify-between border-b border-gray-200 px-4 py-3">
								<div>
									<div class="text-xs font-semibold uppercase tracking-wide text-gray-500">
										{{ translate("Description") }}
									</div>
									<div class="text-sm text-gray-500">
										{{ translate("Primary task context") }}
									</div>
								</div>
								<div class="flex items-center gap-2">
									<button
										v-if="hasDescription && !isEditingDescription"
										type="button"
										class="rounded-md border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50"
										@click="startDescriptionEdit"
									>
										{{ translate("Edit") }}
									</button>
									<button
										v-if="isEditingDescription"
										type="button"
										class="rounded-md border border-gray-200 bg-white px-3 py-1.5 text-xs font-medium text-gray-700 hover:bg-gray-50"
										@click="cancelDescriptionEdit"
									>
										{{ translate("Cancel") }}
									</button>
									<button
										v-if="isEditingDescription"
										type="button"
										class="rounded-md bg-blue-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-blue-700"
										@click="saveDescription"
									>
										{{ translate("Save") }}
									</button>
								</div>
							</div>
							<div class="p-4">
								<div v-if="isEditingDescription" class="space-y-3">
									<textarea
										v-model="editableTask.description"
										rows="8"
										class="w-full rounded-xl border border-gray-300 bg-white text-sm focus:border-blue-500 focus:ring-blue-500"
										:placeholder="translate('Add description...')"
										@paste="handleDescriptionPaste"
										@blur="flushDescriptionAutosave"
									/>
									<div
										v-if="showMarkdownPreview"
										class="markdown-body rounded-xl border border-gray-200 bg-gray-50 p-4 text-sm text-gray-700"
										v-html="descriptionMarkdownPreview"
									></div>
								</div>
								<div v-else-if="hasDescription" class="space-y-3 text-sm leading-6 text-gray-700">
									<div class="markdown-body" v-html="descriptionMarkdownPreview"></div>
								</div>
								<button
									v-else
									type="button"
									class="w-full rounded-xl border border-dashed border-gray-300 px-4 py-8 text-center text-sm text-gray-500 hover:border-blue-300 hover:bg-blue-50 hover:text-blue-700"
									@click="startDescriptionEdit"
								>
									{{ translate("Add description") }}
								</button>
							</div>
						</section>

						<section class="rounded-2xl border border-gray-200 bg-white shadow-sm">
							<div class="flex items-center justify-between border-b border-gray-200 px-4 py-3">
								<div>
									<div class="text-xs font-semibold uppercase tracking-wide text-gray-500">
										{{ translate("Checklist") }}
									</div>
									<div class="text-sm text-gray-500">
										{{ directSubtasks.length ? `${completedSubtasks} / ${directSubtasks.length}` : translate('No subtasks') }}
									</div>
								</div>
								<button
									v-if="canAddSubtask && !showSubtaskInput"
									type="button"
									class="inline-flex items-center gap-1.5 rounded-md border border-blue-200 bg-blue-50 px-3 py-1.5 text-sm font-medium text-blue-700 hover:border-blue-300 hover:bg-blue-100"
									@click="showSubtaskInput = true"
								>
									<Plus class="h-4 w-4" />
									{{ translate("Add subtask") }}
								</button>
							</div>
							<div class="p-4 space-y-4">
								<QuickAddTask
									v-if="canAddSubtask && showSubtaskInput"
									class="rounded-xl border border-blue-200 bg-blue-50/40 !px-3"
									:project-id="task.project"
									:parent-task="task.name"
									:placeholder="translate('Subtask name...')"
									:auto-focus="true"
									:show-cancel="true"
									@created="handleSubtaskCreated"
									@cancel="showSubtaskInput = false"
								/>
								<div>
									<div class="mb-2 flex items-center justify-between text-xs text-gray-500">
										<span>{{ taskCompletion.hint }}</span>
										<span>{{ taskCompletion.label }}</span>
									</div>
									<div class="relative flex h-4 items-center">
										<div class="h-2 w-full overflow-hidden rounded-full bg-gray-100">
											<div
												class="h-full rounded-full transition-all duration-300"
												:class="taskCompletion.percent >= 100 ? 'bg-green-500' : 'bg-blue-500'"
												:style="{ width: taskCompletion.percent + '%' }"
											></div>
										</div>
										<input
											v-if="taskCompletion.source === 'manual' && !isClosed"
											type="range"
											min="0"
											max="100"
											step="5"
											:value="taskCompletion.percent"
											:aria-label="translate('Manual progress')"
											class="absolute inset-0 h-4 w-full cursor-pointer opacity-0"
											@input="editableTask.progress = Number($event.target.value)"
											@change="saveField('progress', Number($event.target.value))"
										/>
									</div>
								</div>

								<div v-if="directSubtasks.length === 0" class="rounded-xl border border-dashed border-gray-300 px-4 py-8 text-center text-sm text-gray-500">
									{{ translate("No subtasks yet") }}
								</div>
								<div v-else class="space-y-2">
									<div
										v-for="child in directSubtasks"
										:key="child.name"
										class="group flex items-start gap-3 rounded-xl border border-gray-100 bg-gray-50 px-3 py-3 cursor-pointer hover:border-blue-200 hover:bg-blue-50 transition-colors"
										@click="openTaskByName(child.name)"
									>
										<component
											:is="child.status === 'Completed' ? CheckCircle2 : Circle"
											:class="['mt-0.5 h-4 w-4 flex-shrink-0', child.status === 'Completed' ? 'text-green-500' : 'text-gray-400']"
										/>
										<div class="min-w-0 flex-1">
							<div :class="['text-sm font-medium', ['Completed', 'Cancelled'].includes(child.status) ? 'text-gray-400 line-through' : 'text-gray-800']">
												{{ child.subject }}
											</div>
											<div class="mt-1 text-xs text-gray-500">
												{{ child.status }}
											</div>
										</div>
										<div class="flex items-center gap-1 flex-shrink-0">
											<ExternalLink class="mt-0.5 h-3.5 w-3.5 text-gray-300 opacity-0 group-hover:opacity-100 transition-opacity" />
											<button
												@click.stop="deleteSubtask(child.name)"
												class="hub-tap mt-0.5 h-3.5 w-3.5 text-gray-300 opacity-0 group-hover:opacity-100 hover:text-red-500 transition-all"
												:title="translate('Delete subtask')"
											>
												<Trash2 class="h-3.5 w-3.5" />
											</button>
										</div>
									</div>
								</div>
							</div>
						</section>

							<section class="rounded-2xl border border-gray-200 bg-white shadow-sm">
								<div class="flex items-center justify-between border-b border-gray-200 px-4 py-3">
									<div>
										<div class="text-xs font-semibold uppercase tracking-wide text-gray-500">
											{{ translate("Activity") }}
										</div>
										<div class="text-sm text-gray-500">
											{{ comments.length }} {{ translate("comments") }}
										</div>
									</div>
									<span class="text-xs text-gray-500">
										{{ task.modified ? `${translate('Last change')} ${formatDateTime(task.modified)}` : '' }}
									</span>
								</div>
								<div class="p-4 space-y-4">
									<div class="space-y-2">
										<div class="text-sm font-medium text-gray-700">
											{{ translate("Add a comment") }}
										</div>
									<div
										:class="{
											'rounded-xl ring-2 ring-blue-400 ring-offset-2':
												isCommentDragOver,
										}"
										@dragover.capture="handleCommentDragOver"
										@dragleave.capture="handleCommentDragLeave"
										@drop.capture="handleCommentDrop"
									>
										<TextEditor
											ref="commentEditorRef"
											:content="commentText"
											@change="handleCommentChange"
											:editable="true"
											:mentions="commentMentionOptions"
											:upload-function="uploadCommentImage"
											:placeholder="() => translate('Type your comment...')"
											editor-class="min-h-[140px] rounded-xl border border-gray-300 bg-white px-4 py-3 text-sm focus-within:border-blue-500 focus-within:ring-1 focus-within:ring-blue-500"
										/>
									</div>
										<div class="flex justify-end">
											<button
												type="button"
												@click="submitComment"
												:disabled="commentSubmitting || !commentHasContent"
												class="inline-flex items-center gap-2 rounded-md bg-blue-600 px-3 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50"
											>
												<span v-if="commentSubmitting" class="h-4 w-4 animate-spin rounded-full border-2 border-white border-t-transparent"></span>
												{{ translate("Post Comment") }}
											</button>
										</div>
									</div>
									<div v-if="commentsLoading" class="py-8 text-center">
										<div class="mx-auto h-6 w-6 animate-spin rounded-full border-b-2 border-blue-600"></div>
									</div>
									<div v-else-if="comments.length === 0" class="py-8 text-center text-sm text-gray-500">
										{{ translate("No comments yet") }}
									</div>
									<div v-else class="space-y-3">
										<div
											v-for="comment in comments"
											:key="comment.name"
											class="rounded-xl border border-gray-200 bg-gray-50 p-4"
										>
											<div class="mb-2 flex items-center justify-between gap-3">
												<div class="text-xs font-semibold text-gray-700">
													{{ comment.comment_by || comment.owner }}
												</div>
												<div class="text-xs text-gray-500">{{ formatDate(comment.creation) }}</div>
											</div>
											<div class="text-sm text-gray-700 whitespace-pre-wrap" @error.capture="handleCommentAttachmentError" v-html="renderCommentContent(comment.content)"></div>
										</div>
									</div>
								</div>
							</section>
					</div>

					<aside class="min-w-0 space-y-4">
						<section class="rounded-2xl border border-gray-200 bg-white shadow-sm">
							<div class="border-b border-gray-200 px-4 py-3">
								<div class="text-xs font-semibold uppercase tracking-wide text-gray-500">
									{{ translate("Assignee") }}
								</div>
							</div>
							<div class="p-4">
								<div
									class="transition focus-within:ring-2 focus-within:ring-blue-500 focus-within:ring-offset-1"
									:class="shortcutHighlight === 'assignee' ? 'ring-2 ring-blue-400 rounded-xl' : ''"
								>
									<UserSelect
										ref="assigneeControlRef"
										:model-value="task._assign"
										:placeholder="translate('Assign user...')"
										@add="handleAddAssignee"
										@remove="handleRemoveAssignee"
									/>
								</div>
							</div>
						</section>

						<section class="rounded-2xl border border-gray-200 bg-white shadow-sm">
							<button
								type="button"
								class="flex w-full items-center justify-between px-4 py-3 text-left"
								:class="sectionStates.context ? 'border-b border-gray-200' : ''"
								@click="toggleSection('context')"
							>
								<div class="text-xs font-semibold uppercase tracking-wide text-gray-500">
									{{ translate("Context") }}
								</div>
								<ChevronDown :class="['h-4 w-4 text-gray-400 transition-transform', sectionStates.context ? 'rotate-180' : '']" />
							</button>
							<div v-if="sectionStates.context" class="space-y-4 p-4">
								<div v-if="!parentTaskInfo">
									<div class="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
										{{ translate("Parent task") }}
									</div>
									<div class="flex items-center gap-2">
										<select
											v-model="selectedParentName"
											class="min-w-0 flex-1 rounded-xl border border-gray-300 text-sm focus:border-blue-500 focus:ring-blue-500"
											:disabled="isLinkingParent"
										>
											<option value="">{{ translate("No parent task") }}</option>
											<option v-for="candidate in parentCandidates" :key="candidate.name" :value="candidate.name">
												{{ candidate.subject }} ({{ candidate.name }})
											</option>
										</select>
										<button
											type="button"
											class="inline-flex shrink-0 items-center gap-1 rounded-xl border border-gray-300 bg-white px-3 py-2 text-sm font-medium text-blue-600 hover:bg-blue-50 disabled:opacity-50"
											:disabled="!selectedParentName || isLinkingParent"
											@click="linkToParent"
										>
											<Link2 class="h-4 w-4" />
											{{ translate("Attach") }}
										</button>
									</div>
								</div>
								<div v-if="parentTaskInfo">
									<div class="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
										{{ translate("Parent task") }}
									</div>
									<div class="flex items-center gap-2 rounded-xl border border-gray-200 bg-gray-50 px-3 py-2">
										<button
											type="button"
											class="min-w-0 flex-1 text-left text-sm font-medium text-blue-600 hover:underline"
											:title="parentTaskInfo.name"
											@click="navigateToParent"
										>
											<span class="block truncate">{{ parentTaskInfo.subject }}</span>
											<span class="block text-xs font-normal text-gray-500">{{ parentTaskInfo.name }}</span>
										</button>
										<button
											type="button"
											class="inline-flex shrink-0 items-center gap-1 rounded-lg border border-gray-300 bg-white px-2 py-1 text-xs font-medium text-gray-700 hover:bg-red-50 hover:text-red-600 disabled:opacity-50"
											:disabled="isUnlinkingParent"
											:title="translate('Detach from parent task')"
											@click="unlinkFromParent"
										>
											<Unlink class="h-3.5 w-3.5" />
											{{ translate("Detach") }}
										</button>
									</div>
								</div>
								<div>
									<div class="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
										{{ translate("Project") }}
									</div>
									<select
										v-model="editableTask.project"
										@change="handleProjectChange"
										class="w-full rounded-xl border border-gray-300 text-sm focus:border-blue-500 focus:ring-blue-500"
									>
										<option
											v-for="proj in store.allProjects"
											:key="proj.name"
											:value="proj.name"
										>
											{{ proj.project_name }}
										</option>
									</select>
								</div>
								<div>
									<div class="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
										{{ translate("Milestone") }}
									</div>
									<select
										:value="editableTask.milestone || ''"
										@change="handleMilestoneChange"
										class="w-full rounded-xl border border-gray-300 text-sm focus:border-blue-500 focus:ring-blue-500"
									>
										<option value="">{{ translate("No milestone") }}</option>
										<option
											v-for="milestone in store.milestones"
											:key="milestone.name"
											:value="milestone.name"
										>
											{{ milestone.milestone_name }}
										</option>
									</select>
								</div>
								<div>
									<div class="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
										{{ translate("Reference link") }}
									</div>
									<div class="flex items-center gap-2">
										<input
											v-model="editableTask.reference_link"
											type="url"
											@blur="saveField('reference_link', editableTask.reference_link)"
											class="min-w-0 flex-1 rounded-xl border border-gray-300 text-sm focus:border-blue-500 focus:ring-blue-500"
											:placeholder="translate('GitHub branch, documentation, or another URL')"
										/>
										<a
											v-if="referenceLinkUrl"
											:href="referenceLinkUrl"
											target="_blank"
											rel="noopener noreferrer"
											:title="translate('Open link')"
											class="inline-flex shrink-0 items-center gap-1 rounded-xl border border-gray-300 px-3 py-2 text-sm font-medium text-blue-600 hover:bg-blue-50"
										>
											{{ translate("Open link") }}
											<span aria-hidden="true">↗</span>
										</a>
									</div>
								</div>
							</div>
						</section>

						<section class="rounded-2xl border border-gray-200 bg-white shadow-sm">
							<div class="border-b border-gray-200 px-4 py-3">
								<div class="text-xs font-semibold uppercase tracking-wide text-gray-500">
									{{ translate("Schedule") }}
								</div>
							</div>
							<div class="space-y-4 p-4">
								<div class="flex flex-col gap-2">
									<div class="text-xs font-medium uppercase tracking-wide text-gray-500">
										{{ translate("Due date") }}
									</div>
									<div class="relative" :class="shortcutHighlight === 'due' ? 'ring-2 ring-blue-400 rounded-xl' : ''">
										<DatePickerField
											ref="dueInputRef"
											id="task-detail-due-date"
											v-model="editableTask.exp_end_date"
											button-class="rounded-xl"
											@update:model-value="handleActualDateBlur('exp_end_date')"
										/>
										<button
											ref="dueLabelRef"
											type="button"
											class="mt-2 text-xs font-medium text-blue-600 hover:text-blue-800"
											@click="toggleDuePresets"
										>
											{{ translate("Quick presets") }}
										</button>
										<Transition name="menu-fade">
											<div
												v-if="showDuePresets"
												ref="duePresetsRef"
												id="due-presets-panel"
												class="absolute z-20 mt-2 w-full rounded-xl border border-gray-200 bg-white p-2 shadow-lg"
												@click.stop
											>
												<button
													v-for="preset in duePresetOptions"
													:key="preset.label"
													type="button"
													class="w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-gray-50"
													@click="handleDuePresetClick(preset)"
												>
													{{ preset.label }}
												</button>
											</div>
										</Transition>
									</div>
								</div>
								<div class="grid grid-cols-2 gap-3">
									<div>
										<div class="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
											{{ translate("Start") }}
										</div>
										<DatePickerField
											id="task-detail-start-date"
											v-model="editableTask.exp_start_date"
											button-class="rounded-xl"
											@update:model-value="handleActualDateBlur('exp_start_date')"
										/>
									</div>
									<div>
										<div class="mb-2 text-xs font-medium uppercase tracking-wide text-gray-500">
											{{ translate("Expected time") }}
										</div>
										<input
											v-model.number="editableTask.expected_time"
											type="number"
											min="0"
											step="0.25"
											@blur="saveField('expected_time', editableTask.expected_time)"
											class="w-full rounded-xl border border-gray-300 text-sm focus:border-blue-500 focus:ring-blue-500"
											:placeholder="translate('e.g. 4')"
										/>
									</div>
								</div>
								<div v-if="editableTask.status === 'Completed'" class="flex flex-col gap-2">
									<div class="text-xs font-medium uppercase tracking-wide text-gray-500">
										{{ translate("Completed on") }}
									</div>
									<DatePickerField
										id="task-detail-completed-date"
										v-model="editableTask.completed_on"
										button-class="rounded-xl"
										@update:model-value="saveField('completed_on', editableTask.completed_on)"
									/>
									<div v-if="editableTask.completed_by" class="text-xs text-gray-600">
										{{ translate("Completed by") }}:
										{{ editableTask.completed_by_name || editableTask.completed_by }}
									</div>
								</div>
								<div v-if="dateValidationError" class="text-xs text-red-600">
									{{ dateValidationError }}
								</div>
								<div v-if="editableTask.is_overdue" class="flex flex-wrap gap-2">
									<button
										type="button"
										class="rounded-md border border-blue-100 bg-blue-50 px-2.5 py-1.5 text-xs font-medium text-blue-700"
										@click="shiftDueToTomorrow"
									>
										{{ translate("Push by 1 day") }}
									</button>
									<button
										type="button"
										class="rounded-md border border-blue-100 bg-blue-50 px-2.5 py-1.5 text-xs font-medium text-blue-700"
										@click="markAsWorking"
									>
										{{ translate("Mark working") }}
									</button>
								</div>
							</div>
						</section>

						<section class="rounded-2xl border border-gray-200 bg-white shadow-sm">
							<div class="border-b border-gray-200 px-4 py-3">
								<div class="text-xs font-semibold uppercase tracking-wide text-gray-500">
									{{ translate("Time Log") }}
								</div>
							</div>
							<div class="space-y-4 p-4">
								<div class="flex items-center justify-between gap-2">
									<div class="text-xs text-gray-500">
										{{ currentTimelogs.total_hours > 0 ? `${currentTimelogs.total_hours.toFixed(2)} hrs` : translate("No entries") }}
									</div>
									<button
										type="button"
										@click="openTimeLogModalWithPreset({ hours: 1, autoFocus: true })"
										class="inline-flex items-center gap-1 rounded-md border border-gray-200 bg-white px-3 py-2 text-xs font-medium text-blue-600 hover:bg-blue-50"
									>
										<Plus class="h-3.5 w-3.5" />
										{{ translate("Add time") }}
									</button>
								</div>
								<div v-if="timelogsLoading" class="py-6 text-center">
									<div class="mx-auto h-6 w-6 animate-spin rounded-full border-b-2 border-blue-600"></div>
								</div>
								<div v-else-if="currentTimelogs.timelogs.length === 0" class="rounded-xl border border-dashed border-gray-300 px-4 py-6 text-center text-sm text-gray-500">
									{{ translate("No time entries") }}
								</div>
								<div v-else class="space-y-2">
									<div
										v-for="log in currentTimelogs.timelogs"
										:key="log.timelog_name"
										class="rounded-xl border border-gray-200 bg-gray-50 p-3 text-sm"
									>
										<div class="flex items-start justify-between gap-2">
											<div class="min-w-0 flex-1">
												<div class="mb-1 flex flex-wrap items-center gap-2">
													<Clock class="h-3.5 w-3.5 text-blue-600" />
													<span class="font-semibold text-gray-900">{{ log.hours }} hrs</span>
													<span class="text-xs text-gray-500">{{ log.activity_type }}</span>
												</div>
												<p v-if="log.description" class="mb-1 text-xs text-gray-600 [overflow-wrap:anywhere]">
													{{ log.description }}
												</p>
												<div class="flex items-center gap-2 text-xs text-gray-500">
													<span>{{ log.user_full_name }}</span>
													<span>•</span>
													<span>{{ formatDate(log.from_time) }}</span>
												</div>
												<p
													v-if="isRejectedLog(log) && log.rejection_reason"
													class="mt-1 text-xs text-red-700 [overflow-wrap:anywhere]"
												>
													{{ translate("Rejection Reason") }}: {{ log.rejection_reason }}
												</p>
											</div>
											<!-- Approval stage of the entry's timesheet; plain drafts need no badge -->
											<span
												v-if="getApprovalBadge(log).label !== 'Draft'"
												class="shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium"
												:class="getToneClasses(getApprovalBadge(log).tone)"
											>
												{{ translate(getApprovalBadge(log).label) }}
											</span>
											<button
												v-if="log.timesheet_name"
												@click="openTimesheetInDesk(log)"
												class="hub-tap rounded-md p-1 text-gray-400 hover:bg-gray-100 hover:text-gray-700"
												:title="translate('Open the timesheet in Desk')"
											>
												<ExternalLink class="h-3.5 w-3.5" />
											</button>
											<button
												v-if="log.can_edit"
												@click="openEditTimelog(log)"
												class="hub-tap rounded-md p-1 text-gray-400 hover:bg-blue-100 hover:text-blue-600"
												:title="translate('Edit time log')"
											>
												<Pencil class="h-3.5 w-3.5" />
											</button>
											<button
												@click="handleDeleteTimelog(log.timelog_name)"
												class="hub-tap rounded-md p-1 text-gray-400 hover:bg-red-100 hover:text-red-600"
												:title="translate('Delete time log')"
											>
												<Trash2 class="h-3.5 w-3.5" />
											</button>
										</div>
									</div>
								</div>
							</div>
						</section>
					</aside>
				</div>
			</div>
		</div>

		<div class="border-t border-gray-200 bg-white px-4 py-3">
			<div class="flex items-center justify-between text-xs text-gray-500">
				<div class="flex items-center gap-3">
					<span v-if="task.modified">{{ translate('Last change') }} {{ formatDateTime(task.modified) }}</span>
					<span
						v-if="autosaveIndicatorVisible"
						class="flex items-center gap-1 font-semibold text-emerald-600"
					>
						<span aria-hidden="true">✓</span>
						{{ translate("Saved") }}
					</span>
				</div>
				<span v-if="isSaving" class="text-blue-600">{{ translate("Saving...") }}</span>
			</div>
		</div>

		<!-- Time Log Modal -->
		<TimeLogModal
			:task="task"
			:show="showTimeLogModal"
			:timelog="editingTimelog"
			:default-hours="timeLogModalHours"
			:auto-focus="timeLogModalAutoFocus"
			@close="closeTimeLogModal"
			@save="handleTimeLogSave"
		/>
	</aside>
</template>

<style scoped>
.menu-fade-enter-active,
.menu-fade-leave-active {
	transition: opacity 0.15s ease, transform 0.15s ease;
}

.menu-fade-enter-from,
.menu-fade-leave-to {
	opacity: 0;
	transform: translateY(-4px);
}
</style>
