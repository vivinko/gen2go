import React from 'react'
import { createRoot } from 'react-dom/client'
import Gen2GoChat from './app/app'
import './styles.scss'

window.gen2goChat = (options: Gen2GoChatOptions) => {
    window.gen2goOptions = options
    let targetEl = document.querySelector('body')
    const containerEl = document.createElement('div')
    containerEl.id = 'gen2go-chat-container'
    containerEl.classList.add(window.gen2goOptions.layoutMode!)
    let iconButton: HTMLButtonElement|undefined = undefined
    
    if (window.gen2goOptions.layoutMode === 'popup') {
        containerEl.style.width = '320px'
        containerEl.style.height = '480px'
        containerEl.style.position = 'fixed'
        containerEl.style.display = 'none'
        containerEl.style.bottom = '1em'
        containerEl.style.right = '1em'
        containerEl.style.zIndex = '999999'
    
        iconButton = document.createElement('button')
        iconButton.id = 'gen2go-chat-icon'
        iconButton.innerHTML = '<i class="far fa-comments"></i>'
        iconButton.style.position = 'fixed'
        iconButton.style.bottom = '1em'
        iconButton.style.right = '1em'
        iconButton.style.width = '70px'
        iconButton.style.height = '70px'
        iconButton.style.borderRadius = '50%'
        iconButton.style.border = 'none'
        iconButton.style.backgroundColor = '#007bff'
        iconButton.style.color = 'white'
        iconButton.style.fontSize = '32px'
        iconButton.style.cursor = 'pointer'
        iconButton.style.zIndex = '999999'
        iconButton.style.padding = '0'

        iconButton.addEventListener('click', () => {
            if (iconButton) {
                iconButton.style.display = 'none'
            }
            containerEl.style.display = 'block'
            setTimeout(() => {
                containerEl.classList.add('show')
            }, 10);
        })
    } else if (window.gen2goOptions.layoutMode === 'fullscreen') {
        if (window.gen2goOptions.target) {
            targetEl = document.querySelector(window.gen2goOptions.target)
        }
        containerEl.style.height = '100%'
    }

    document.addEventListener('gen2goClose', (e) => {
        if (containerEl) {
            containerEl.style.display = 'none'
            setTimeout(() => {
                containerEl.classList.remove('show')                
            }, 10);
        }
        if (iconButton) {
            iconButton.style.display = 'block'
        }
    })

    if (targetEl) {
        targetEl.appendChild(containerEl)
        if (iconButton) {
            targetEl.appendChild(iconButton)
        }
        const root = createRoot(containerEl);
        let identifiers: string[] | undefined = undefined;
        if (window.gen2goOptions.identifier) {
            identifiers = [window.gen2goOptions.identifier];
        } else {
            identifiers = window.gen2goOptions.identifiers;
            window.gen2goOptions.sidebar = false;
        }
        if (identifiers === undefined) {
            alert('identifier or identifiers not set!');
            return;
        }
        root.render(<Gen2GoChat identifiers={identifiers} />);
    }
} 
