let _current_modal;

class ModalBase
{
    constructor({ title, content, width = '400px', buttons = [], theme })
    {
        this.id = 'modal-window-id';
        this.title_id = 'modal-window-title-id';

        this.title_text = title?.text || 'Info';
        this.title_icon = title?.icon || 'fas fa-info-circle';
        this.title_style = title?.style || 'text-default';
        this.content = content;
        this.width = width;
        this.buttons = Array.isArray(buttons) ? buttons : [];
        this.theme = theme;
    }

    get _innerHTML()
    {
        const dialog_theme = this.theme !== undefined
                             ? `data-theme="${this.theme}"` : '';
        return `
        <dialog id='${this.id}' ${dialog_theme} class="modal" open>
            <article style="max-width: ${this.width}">
                <header>
                    <button aria-label="Close" rel="prev" 
                            id="${this.id}-close"></button>
                    <p id="${this.title_id}" class="${this.title_style}">
                        <i class="${this.title_icon}"></i>
                        <strong>${this.title_text}</strong>
                    </p>
                </header>
                <div class="modal-body">${this.content}</div>
                <footer>
                  ${this.buttons.map((btn, i) => `
                    <button data-index="${i}">${btn.text}</button>`).join("")}
                    <button id="${this.id}-cancel" 
                            class="secondary">Close</button>
                </footer>
            </article>
        </dialog>
    `;
    }

    _applyListeners()
    {
        this.onEscape = (event) =>
        {
            if (event.key === 'Escape')
                this.close();
        };

        document.getElementById(`${this.id}-close`)
                .addEventListener('click', () => this.close());
        document.getElementById(`${this.id}-cancel`)
                .addEventListener('click', () => this.close());
        document.addEventListener('keydown', this.onEscape);

        const dialog = document.getElementById(this.id);
        dialog.querySelectorAll('button[data-index]').forEach((btn) =>
        {
            btn.addEventListener('click', (e) =>
            {
                const index = e.target.dataset.index;
                this.buttons[index]?.callback?.();
                this.close();
            });
        });
    }

    open()
    {
        if (_current_modal !== undefined)
            _current_modal.close();
        _current_modal = this;
        document.body.insertAdjacentHTML('beforeend', this._innerHTML);
        this._applyListeners();
    }

    close()
    {
        _current_modal = undefined;
        document.removeEventListener('keydown', this.onEscape);
        const dialog = document.getElementById(this.id);
        if (dialog)
            dialog.remove();
    }

    static smoothScroll(domObj)
    {
        let scrollAnchor = document.createElement('span');
        scrollAnchor.style.display = 'block';
        domObj.appendChild(scrollAnchor);
        scrollAnchor.scrollIntoView({ behavior: 'smooth' });
        setTimeout(() => scrollAnchor.remove(), 100);
    }
}

class ModalInfo extends ModalBase
{
    constructor(text)
    {
        super({
            title: {
                text: 'Message',
                icon: 'fas fa-info-circle'
            },
            content: `<h6>${text}</h6>`,
        });
    }
}

class ModalError extends ModalBase
{
    constructor(text)
    {
        super({
            title: {
                text: 'Error',
                style: 'text-red',
                icon: 'fas fa-exclamation-triangle'
            },
            content: `<h6>${text}</h6>`,
        });
    }
}

class ModalConfirm extends ModalBase
{
    constructor(text, callback)
    {
        super({
            title: {
                text: 'Confirm',
                style: 'text-blue',
                icon: 'fas fa-exclamation-triangle'
            },
            content: `<h6>${text}</h6>`,
            buttons: [
                { text: 'Yes', callback },
            ]
        });
    }
}

class ANSISpinner
{
    constructor(containerId)
    {
        this.container = document.getElementById(containerId);
        this.spinnerChars = ['|', '/', '-', '\\'];
        this.interval = null;
        this.index = 0;
    }

    start()
    {
        if (this.interval || !this.container) return;
        this.interval = setInterval(() =>
        {
            this.container.textContent = this.spinnerChars[this.index];
            this.index = (this.index + 1) % this.spinnerChars.length;
        }, 100);
    }

    stop()
    {
        if (this.interval)
        {
            clearInterval(this.interval);
            this.interval = null;
            this.container.textContent = '';
        }
    }
}

class LogWindowBase extends ModalBase
{
    constructor(app, filename, title, icon)
    {
        super({
            title: {
                icon
            },
            width: '80%',
            theme: 'dark',
        });

        this.log_viewer_content_id = 'log-viewer-content-id';

        this.title_text =
            `${title} <span id="ansi-spinner" class="text-monospace"></span>`;
        this.content = `
            <div class="form-terminal">
                <div id="${this.log_viewer_content_id}"></div>
            </div>`;
        this.buttons = [
            { text: 'Download', callback: () => this._download() },
        ];

        this.app = app;
        this.filename = filename;
    }

    get contentObj()
    {
        return document.getElementById(this.log_viewer_content_id);
    }

    _download()
    {
        const text = this.contentObj.innerHTML
                         .replace(Const.BR_TAG_REGEX, '\n')
                         .replace(Const.HTML_TAGS_REGEX, '');
        const blob = new Blob([text], { type: 'text/plain' });
        const url = URL.createObjectURL(blob);
        const aTag = document.createElement('a');
        aTag.href = url;
        aTag.download = this.filename;
        try
        {
            document.body.appendChild(aTag);
            aTag.click();
            URL.revokeObjectURL(url);
        } finally
        {
            document.body.removeChild(aTag);
        }
    }
}

class InstanceLogWindow extends LogWindowBase
{
    constructor(app, log_index, log_name, instance_id, pod_name)
    {
        const escName = highlightedText(pod_name ? pod_name : instance_id);
        const escLogName = highlightedText(log_name);
        const title = `Log ${escLogName} of ${escName}`;
        super(app, log_name, title, 'fas fa-file-code');

        this.instance_id = instance_id;
        this.pod_name = pod_name;
        this.log_index = log_index;
        this.spinner = undefined;
    }

    open()
    {
        super.open();

        this.spinner = new ANSISpinner('ansi-spinner');
        this.spinner.start();
        const args = {
            instance_id: this.instance_id,
            pod_name: this.pod_name,
            log_index: this.log_index
        }
        this.app.socket_signals.emitAndHandleError('fetch_instance_log', args)
            .then((response) =>
            {
                this.spinner.stop();
                if (!response.success) return;

                this.contentObj.innerHTML = '';
                response.data.forEach(log =>
                {
                    this.contentObj.insertAdjacentHTML(
                        "beforeend", `${log}<br/>`);
                });
                ModalBase.smoothScroll(this.contentObj);
            });
    }
}

class ActionLogWindow extends LogWindowBase
{
    constructor(name, app)
    {
        const escName = highlightedText(name);
        const title = `Action log of ${escName}`;
        super(app, name + '.txt', title, 'fas fa-laptop-code');

        this.name = name;
        this.logs = [];
        this.fetching_logs = false;
        this.fetch_log_timer = undefined;
        this.fetch_logs_id = 0;
    }

    open()
    {
        super.open();
        this.spinner = new ANSISpinner('ansi-spinner');
        this.connectSignals();
        this.requestActionLog();
    }

    close()
    {
        this.disconnectSignals();
        super.close();
    }

    connectSignals()
    {
        this.app.socket_signals.instance_updated.add(
            this.handleInstanceOrPodUpdate, this);
        this.app.socket_signals.pod_updated.add(
            this.handleInstanceOrPodUpdate, this);
        this.app.socket_signals.connected.add(this.requestActionLog, this);
    }

    disconnectSignals()
    {
        this.app.socket_signals.instance_updated.remove(
            this.handleInstanceOrPodUpdate, this);
        this.app.socket_signals.pod_updated.remove(
            this.handleInstanceOrPodUpdate, this);
        this.app.socket_signals.connected.remove(this.requestActionLog, this);

        this._stopFetchLog();
    }

    _stopFetchLog()
    {
        if (this.fetch_log_timer !== undefined)
        {
            clearTimeout(this.fetch_log_timer);
            this.fetch_log_timer = undefined;
        }
        this.fetch_logs_id++;
        this.fetching_logs = false;
    }

    handleInstanceOrPodUpdate(data)
    {
        if (data.name === this.name || data.id === this.name)
            this.requestActionLog();
    }

    requestActionLog()
    {
        this._stopFetchLog();
        // noinspection JSIgnoredPromiseFromCall
        this._requestActionLog(0);
    }

    async _requestActionLog(start_line)
    {
        if (!this.fetching_logs)
            this.spinner.start();

        this.fetching_logs = true;
        this.logs.length = start_line;
        const args = {
            name: this.name,
            output_html: true,
            start_line
        };
        const fetch_id = this.fetch_logs_id;
        const response = await this.app.socket_signals.emitAndHandleError(
            'fetch_action_log', args);
        this.handleUpdatingLogs(response, fetch_id);
    }

    handleUpdatingLogs(response, fetch_id)
    {
        if (this !== _current_modal)
            return;
        if (fetch_id !== this.fetch_logs_id)
            return;
        if (!response.success)
        {
            this.fetching_logs = false;
            this.spinner.stop();
            return;
        }
        const data = response.data;
        const newLog = data.log;
        if (newLog.length > 0)
        {
            if (this.logs.length === 0)
                this.contentObj.innerHTML = '';
            this._appendLog(newLog);
            this.logs.push(...newLog);
        }

        if (data.is_updating)
        {
            this.fetch_log_timer = setTimeout(() =>
            {
                if (fetch_id !== this.fetch_logs_id)
                    return;
                this.fetch_log_timer = undefined;
                // noinspection JSIgnoredPromiseFromCall
                this._requestActionLog(this.logs.length);
            }, 1000 * Const.FETCHING_LOG_TIMEOUT_SEC);
        } else
        {
            this.fetching_logs = false;
            this.spinner.stop();
        }
    }

    _appendLog(logs)
    {
        logs.forEach(log =>
        {
            this.contentObj.insertAdjacentHTML(
                "beforeend",
                `<span class="text-blue">${formatTimestamp(
                    log.ts)}</span> ${log.msg}<br/>`);
        });

        ModalBase.smoothScroll(this.contentObj);
    }
}

class InstanceUpdateWindow extends ModalBase
{
    constructor(title, revision, has_restart, callback)
    {
        super({
            title: {
                icon: 'fas fa-cloud-upload-alt'
            },
            width: '500px',
        });

        revision ??= '';

        this.title_text = `Update revision for ${title}`;
        this.revision_input_id = 'modal-git-revision-input-id';
        this.restart_checkbox_id = 'modal-git-restart-checkbox-id';

        this.content = `
            <input id="${this.revision_input_id}" value="${revision}"
                   placeholder="Enter branch or revision or version"/>`;
        if (has_restart)
        {
            this.content +=
                this.genCheckbox(this.restart_checkbox_id, 'Restart instance');
        }

        this.buttons = [
            { text: 'Update', callback: () => this.instanceUpdate() },
        ];
        this.callback = callback;
    }

    genCheckbox(id, name)
    {
        return `<label style="margin-top: 5px">
                    <input id="${id}" type="checkbox" checked/>${name}
                </label>`;
    }

    getCheckboxValue(id)
    {
        const checkbox = document.getElementById(id);
        if (!checkbox)
            return true;
        return checkbox.checked;
    }

    instanceUpdate()
    {
        if (this.callback !== undefined)
        {
            const revision = document.getElementById(
                this.revision_input_id).value;
            const restart = this.getCheckboxValue(this.restart_checkbox_id);
            this.close();
            this.callback({ revision, restart });
        } else
        {
            this.close();
        }
    }
}
