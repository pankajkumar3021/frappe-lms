import { flushPromises, mount } from '@vue/test-utils'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'

const server = vi.hoisted(() => ({
	data: {} as Record<string, unknown>,
	errors: {} as Record<string, unknown>,
	calls: [] as { url: string; params?: any }[],
}))

vi.mock('frappe-ui', async () => {
	const actual = (await vi.importActual('frappe-ui')) as Record<string, unknown>
	return {
		...actual,
		toast: { error: () => {}, success: () => {} },
		usePageMeta: () => {},
		createResource: (options: any) => {
			const resource = {
				data: null as unknown,
				loading: false,
				fetch(params?: unknown) {
					server.calls.push({ url: options.url, params })
					if (options.url in server.errors) {
						options.onError?.(server.errors[options.url])
						return Promise.reject(server.errors[options.url])
					} else if (options.url in server.data) {
						resource.data = server.data[options.url]
						options.onSuccess?.(resource.data)
					}
					return Promise.resolve(resource.data)
				},
				submit: (params?: unknown) => resource.fetch(params),
				reload: () => resource.fetch(),
			}
			if (options.auto) resource.fetch()
			return resource
		},
	}
})
vi.mock('@/stores/session', () => ({
	sessionStore: () => ({ brand: { favicon: '' } }),
}))

vi.stubGlobal('__', (text: string) => text)

import ExamMarks from '@/pages/Exams/ExamMarks.vue'

const SHEET = 'lms.lms.exams.get_marks_sheet'
const SAVE = 'lms.lms.exams.save_marks'

function sheet(overrides: Record<string, unknown> = {}) {
	const pending = { state: 'Pending', score: null }
	return {
		exam: 'e1',
		batch: 'b1',
		title: 'January test',
		status: 'Draft',
		return_note: null,
		can_edit: true,
		can_approve: false,
		missing: 3,
		sections: [
			{ subject: 'Maths', max_marks: 25 },
			{ subject: 'English', max_marks: 25 },
		],
		rows: [
			{
				member: 'a@x.com',
				member_name: 'Asha',
				absent: false,
				marks: { Maths: { state: 'Scored', score: 20 }, English: pending },
			},
			{
				member: 'b@x.com',
				member_name: 'Bala',
				absent: false,
				marks: { Maths: pending, English: pending },
			},
		],
		...overrides,
	}
}

async function render(data = sheet()) {
	server.data[SHEET] = data
	const router = createRouter({
		history: createMemoryHistory(),
		routes: [
			{
				path: '/tests/progress/:batchName/:member',
				name: 'ProgressReport',
				component: { template: '<div/>' },
			},
			{
				path: '/tests/:examName/print',
				name: 'MarkList',
				component: { template: '<div/>' },
			},
			{ path: '/tests', name: 'Exams', component: { template: '<div/>' } },
			{
				path: '/tests/:examName',
				name: 'ExamMarks',
				component: ExamMarks,
				props: true,
			},
		],
	})
	router.push('/tests/e1')
	await router.isReady()
	const wrapper = mount(
		{ template: '<router-view />' },
		{
			global: {
				plugins: [router],
				mocks: { __: (text: string) => text },
				stubs: {
					PageHeader: { template: '<div><slot name="actions" /></div>' },
				},
			},
		}
	)
	await flushPromises()
	return wrapper
}

const input = (wrapper: any, label: string) =>
	wrapper.find(`input[aria-label="${label}"]`)
const button = (wrapper: any, label: string) =>
	wrapper.findAll('button').find((b: any) => b.text() === label)

beforeEach(() => {
	server.data = {}
	server.errors = {}
	server.calls = []
})

describe('marks grid', () => {
	it('save sends only changed cells', async () => {
		const wrapper = await render()
		expect(input(wrapper, 'Asha, Maths').element.value).toBe('20')
		await input(wrapper, 'Bala, English').setValue('NT')
		await input(wrapper, 'Asha, Maths').setValue('22')
		await input(wrapper, 'Asha, Maths').setValue('20')
		await input(wrapper, 'Bala, Absent').setValue(true)
		await button(wrapper, 'Save').trigger('click')
		const sent = server.calls.find((c) => c.url === SAVE)?.params
		expect(sent.exam).toBe('e1')
		expect(sent.cells).toEqual([
			{ member: 'b@x.com', subject: 'English', value: 'NT' },
			{ member: 'b@x.com', absent: true },
		])
	})

	it('submit is disabled while cells are missing or unsaved', async () => {
		const incomplete = await render()
		expect(button(incomplete, 'Submit').attributes('disabled')).toBeDefined()
		const complete = await render(sheet({ missing: 0 }))
		expect(button(complete, 'Submit').attributes('disabled')).toBeUndefined()
		await input(complete, 'Asha, Maths').setValue('21')
		expect(button(complete, 'Submit').attributes('disabled')).toBeDefined()
	})

	it('approve and return show only when can_approve and awaiting approval', async () => {
		const waiting = { status: 'Awaiting Approval', can_edit: false, missing: 0 }
		for (const [data, shown] of [
			[sheet({ ...waiting, can_approve: true }), true],
			[sheet({ ...waiting, can_approve: false }), false],
			[sheet({ can_approve: true, missing: 0 }), false],
		] as const) {
			const wrapper = await render(data)
			expect(Boolean(button(wrapper, 'Approve'))).toBe(shown)
			expect(Boolean(button(wrapper, 'Return'))).toBe(shown)
		}
	})

	it('inputs are read-only while awaiting approval', async () => {
		const wrapper = await render(
			sheet({ status: 'Awaiting Approval', can_edit: false })
		)
		expect(input(wrapper, 'Asha, Maths').attributes('readonly')).toBeDefined()
		expect(input(wrapper, 'Asha, Absent').attributes('disabled')).toBeDefined()
		expect(button(wrapper, 'Save')).toBeUndefined()
	})

	it('a server refusal keeps what was typed', async () => {
		server.errors[SAVE] = { messages: ['Enter a number from 0 to 25, or NT.'] }
		const wrapper = await render()
		await input(wrapper, 'Bala, Maths').setValue('99')
		await button(wrapper, 'Save').trigger('click')
		await flushPromises()
		expect(input(wrapper, 'Bala, Maths').element.value).toBe('99')
		expect(button(wrapper, 'Save').attributes('disabled')).toBeUndefined()
	})

	it('shows why a test was returned', async () => {
		const wrapper = await render(sheet({ return_note: 'Check Maths' }))
		expect(wrapper.text()).toContain('Check Maths')
	})
})
