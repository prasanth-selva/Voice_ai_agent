import '@testing-library/jest-dom/vitest'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { MemoryRouter } from 'react-router-dom'

import { App } from './App'

describe('App', () => {
  it('shows the public landing page and account entry points', () => {
    render(<MemoryRouter><App /></MemoryRouter>)

    expect(screen.getByText('RepairFlow AI')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sign in' })).toHaveAttribute('href', '/login')
  })
})
