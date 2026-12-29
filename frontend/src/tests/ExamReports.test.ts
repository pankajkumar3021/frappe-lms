import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'

const server = vi.hoisted(() => ({
	data: {} as Record<string, unknown>,
}))

vi.mock('frappe-ui', async () => {
	const actual = (await vi.importActual('frappe-ui')) as Record<string, unknown>
	return {
		...actual,
		usePageMeta: () => {},
		createResource: (options: any) => ({
			loading: false,
			fetch() {
				if (options.url in server.data)
					options.onSuccess?.(server.data[options.url])
			},
		}),
	}
})
vi.mock('@/stores/session', () => ({
	sessionStore: () => ({ brand: { favicon: '' } }),
}))

vi.stubGlobal('__', (text: string) => text)

import MarkList from '@/pages/Exams/MarkList.vue'
import ProgressReport from '@/pages/Exams/ProgressReport.vue'

const section = (subject: string, state: string, score: number | null) => ({
	subject,
	max_marks: 25,
	state,
	score,
})

async function render(component: any, props: Record<string, string>) {
	const wrapper = mount(component, {
		props,
		global: {
			mocks: { __: (text: string) => text },
			stubs: { PageHeader: { template: '<div><slot name="actions" /></div>' } },
		},
	})
	await flushPromises()
	return wrapper
}

beforeEach(() => {
	server.data = {}
})

describe('printable reports', () => {
	it('mark list shows AB and NT', async () => {
		const row = {
			member: 'a@x.com',
			member_name: 'Asha',
			absent: false,
			sections: [
				section('Maths', 'Scored', 20),
				section('Biology', 'Not Taken', null),
			],
			total: 20,
			out_of: 25,
			percentage: 80,
			rank: 1,
		}
		server.data['lms.lms.exams.mark_list'] = {
			title: 'January test',
			batch_title: 'Class 11 A',
			exam_date: '2027-01-10',
			sections: [
				{ subject: 'Maths', max_marks: 25 },
				{ subject: 'Biology', max_marks: 25 },
			],
			rows: [
				row,
				{
					...row,
					member: 'b@x.com',
					member_name: 'Bala',
					absent: true,
					total: null,
					percentage: null,
					rank: null,
				},
			],
		}
		const wrapper = await render(MarkList, { examName: 'e1' })
		const cells = wrapper
			.findAll('tbody tr')
			.map((tr) => tr.findAll('td').map((td) => td.text()))
		expect(cells[0]).toEqual(['1', 'Asha', '20', 'NT', '20 / 25', '80%'])
		expect(cells[1]).toEqual(['–', 'Bala', 'AB', 'AB', '–', '–'])
		expect(wrapper.text()).toContain('Print')
	})

	it('progress report omits rank when the data has none', async () => {
		const result = {
			exam: 'e1',
			title: 'January test',
			exam_date: '2027-01-10',
			absent: false,
			sections: [section('Maths', 'Scored', 20)],
			total: 20,
			out_of: 25,
			percentage: 80,
			change: null,
		}
		const report = (results: unknown[]) => ({
			member_name: 'Asha',
			batch_title: 'Class 10 A',
			results,
		})
		server.data['lms.lms.exams.progress_report'] = report([result])
		const props = { batchName: 'b1', member: 'a@x.com' }
		const own = await render(ProgressReport, props)
		expect(own.text()).toContain('January test')
		expect(own.text()).not.toContain('Rank')
		server.data['lms.lms.exams.progress_report'] = report([
			{ ...result, rank: 2 },
		])
		const staff = await render(ProgressReport, props)
		expect(staff.text()).toContain('Rank')
	})
})
