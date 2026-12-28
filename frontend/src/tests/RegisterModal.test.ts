import { describe, expect, it, vi, beforeEach } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'

const h = vi.hoisted(() => ({ callMock: vi.fn() }))

vi.mock('frappe-ui', async (importOriginal) => ({
	...(await importOriginal<typeof import('frappe-ui')>()),
	call: h.callMock,
}))

import RegisterModal from '@/components/Registration/RegisterModal.vue'

function mountModal() {
	return mount(RegisterModal, {
		props: { modelValue: true },
		attachTo: document.body,
		global: { mocks: { __: (s: string) => s } },
	})
}

describe('RegisterModal', () => {
	beforeEach(() => {
		h.callMock.mockReset()
		document.body.innerHTML = ''
	})

	it('shows the Gradex logo and a disabled Get OTP button until a valid mobile is entered', async () => {
		const wrapper = mountModal()
		await flushPromises()

		const logo = document.querySelector('img[alt="Gradex Classes"]')
		expect(logo?.getAttribute('src')).toBeTruthy()

		const submit = () =>
			Array.from(document.querySelectorAll('button')).find((b) =>
				b.textContent?.includes('Get OTP'),
			) as HTMLButtonElement
		expect(submit().disabled).toBe(true)

		const field = document.querySelector('input') as HTMLInputElement
		field.value = '98776'
		field.dispatchEvent(new Event('input'))
		await flushPromises()
		expect(submit().disabled).toBe(true)

		wrapper.unmount()
	})

	it('moves from mobile to OTP to details, sending each step to the server', async () => {
		h.callMock.mockResolvedValue({})
		const wrapper = mountModal()
		await flushPromises()

		const field = document.querySelector('input') as HTMLInputElement
		field.value = '9877654335'
		field.dispatchEvent(new Event('input'))
		await flushPromises()

		const form = document.querySelector('form') as HTMLFormElement
		form.dispatchEvent(new Event('submit'))
		await flushPromises()

		expect(h.callMock).toHaveBeenCalledWith(
			'lms.lms.registration.send_registration_otp',
			{ contact_number: '9877654335' },
		)
		expect(document.body.textContent).toContain('Enter the OTP')

		const otp = document.querySelector(
			'input[autocomplete="one-time-code"]',
		) as HTMLInputElement
		otp.value = '123456'
		otp.dispatchEvent(new Event('input'))
		await flushPromises()
		;(document.querySelector('form') as HTMLFormElement).dispatchEvent(
			new Event('submit'),
		)
		await flushPromises()

		expect(h.callMock).toHaveBeenCalledWith(
			'lms.lms.registration.verify_registration_otp',
			{ contact_number: '9877654335', otp: '123456' },
		)
		expect(document.body.textContent).toContain('Tell us about yourself')

		wrapper.unmount()
	})

	it('shows the server message when the OTP is wrong', async () => {
		h.callMock
			.mockResolvedValueOnce({})
			.mockRejectedValueOnce({ messages: ['Incorrect OTP'] })
		const wrapper = mountModal()
		await flushPromises()

		const field = document.querySelector('input') as HTMLInputElement
		field.value = '9877654335'
		field.dispatchEvent(new Event('input'))
		await flushPromises()
		;(document.querySelector('form') as HTMLFormElement).dispatchEvent(
			new Event('submit'),
		)
		await flushPromises()

		const otp = document.querySelector(
			'input[autocomplete="one-time-code"]',
		) as HTMLInputElement
		otp.value = '000000'
		otp.dispatchEvent(new Event('input'))
		await flushPromises()
		;(document.querySelector('form') as HTMLFormElement).dispatchEvent(
			new Event('submit'),
		)
		await flushPromises()

		expect(document.querySelector('[role="alert"]')?.textContent).toContain(
			'Incorrect OTP',
		)
		wrapper.unmount()
	})
})
