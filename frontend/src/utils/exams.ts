export type ExamStatus =
	| 'Draft'
	| 'Announced'
	| 'Awaiting Approval'
	| 'Published'

export const statusTheme: Record<
	ExamStatus,
	'gray' | 'blue' | 'amber' | 'green'
> = {
	Draft: 'gray',
	Announced: 'blue',
	'Awaiting Approval': 'amber',
	Published: 'green',
}

export type ExamListRow = {
	name: string
	title: string
	kind: string
	batch: string
	batch_title: string
	exam_date: string
	status: ExamStatus
}

export type MarkCell = {
	state: 'Pending' | 'Scored' | 'Not Taken'
	score: number | null
}

export type SectionMark = MarkCell & { subject: string; max_marks: number }

export type ExamResult = {
	exam: string
	title: string
	exam_date: string
	batch: string
	member: string
	member_name: string
	absent: boolean
	sections: SectionMark[]
	total: number | null
	out_of: number
	percentage: number | null
	rank?: number | null
	change: number | null
}

export function markText(mark: SectionMark): string {
	if (mark.state === 'Scored') return `${mark.score} / ${mark.max_marks}`
	return mark.state === 'Not Taken' ? __('Not taken') : '–'
}

export function shortMark(mark: SectionMark, absent: boolean): string {
	if (absent) return 'AB'
	if (mark.state === 'Scored') return String(mark.score)
	return mark.state === 'Not Taken' ? 'NT' : '–'
}

/** A resource reports a failure to onError and then rejects as well. */
export const handled = (request: unknown) => {
	Promise.resolve(request).catch(() => {})
}

export const CLASS_OPTIONS = [
	'',
	'Under Class 5',
	...Array.from({ length: 8 }, (_, index) => `Class ${index + 5}`),
]
