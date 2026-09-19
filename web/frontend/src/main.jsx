import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import './App.css'

// 主题：localStorage 优先，否则 prefers-color-scheme
const saved = localStorage.getItem('dc-theme')
if (saved) {
  document.documentElement.setAttribute('data-theme', saved)
} else if (window.matchMedia?.('(prefers-color-scheme: light)').matches) {
  document.documentElement.setAttribute('data-theme', 'light')
}

ReactDOM.createRoot(document.getElementById('root')).render(<App />)
