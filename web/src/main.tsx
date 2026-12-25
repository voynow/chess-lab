import './base.css' // first, so each app's scoped sheet can build on it
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { Shell } from './Shell'

createRoot(document.getElementById('root')!).render(<StrictMode><Shell /></StrictMode>)
