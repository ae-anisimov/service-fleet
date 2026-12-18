class BaseRow
{
    constructor(app, data)
    {
        this.app = app;
        this.columns = app.columns;

        this.id = undefined;
        this.name = undefined;
        this._status = undefined;
        this.revision = undefined;
        this.repo_url = undefined;
        this.changelog_url = undefined;
        this.is_repo = false;

        this.row_id = undefined;

        this.updateData(data);
    }

    get status()
    {
        return this._status;
    }

    _hasUpdatableStatus()
    {
        return false;
    }

    get canUpdate()
    {
        if (this.app.readonly || !this._hasUpdatableStatus())
            return false;
        return !!this.revision;
    }

    get git_branch()
    {
        if (!this.revision)
            return;
        return this.revision.branch || this.revision.hash;
    }

    get git_hash()
    {
        if (!this.revision)
            return;
        return this.revision.hash;
    }

    get custom_version()
    {
        if (!this.revision)
            return;
        return this.revision.version;
    }

    updateData(data)
    {
    }

    getTooltipForPod(name, host)
    {
        let tooltip = `Pod ${name}`;
        if (host)
            tooltip += ` (${host})`;
        return tooltip;
    }

    getPodLink(name, host, os, status)
    {
        const parts = [];
        if (status)
            parts.push(StyledServiceStatus[status]);
        const platform = os ? PlatformIcons[os] : null;
        if (platform)
            parts.push(platform);
        const tooltip = this.getTooltipForPod(name, host);
        parts.push(createHrefStr(`/pod/${name}`, name, tooltip));
        return parts.join(' ');
    }

    renderStatus()
    {
        const container = document.createElement("div");
        container.classList.add('link-container');

        const link = createLink({
            tooltip: 'Open action log',
            text: '<i class="fas fa-laptop-code"></i>',
            onclick: () =>
            {
                new ActionLogWindow(this.id || this.name, this.app).open();
            }
        });
        container.appendChild(link);

        const span = document.createElement("span");
        span.innerHTML = getStyledStatus(this.status);
        container.appendChild(span);

        return container;
    }

    renderRevision()
    {
        if (!this.revision) return '';

        const container = document.createElement("div");
        container.classList.add('link-container', 'text-monospace');

        const icon = document.createElement("span");
        if (this.git_hash)
            icon.innerHTML = '<i class="fas fa-code-branch"></i>';
        else if (this.custom_version)
            icon.innerHTML = '<i class="far fa-window-maximize"></i>';
        container.appendChild(icon);

        let revision_elem;
        let revision;
        if (this.git_hash)
        {
            revision = this.git_hash;
            const shortHash = revision.slice(0, 8);
            if (this.repo_url)
            {
                revision_elem = createLink({
                    tooltip: revision,
                    text: shortHash,
                    href: `${this.repo_url}/-/commit/${revision}`,
                });
            } else
            {
                revision_elem = document.createElement("span");
                revision_elem.innerHTML =
                    `<span data-tooltip="${revision}">${shortHash}</span>`;
            }
        } else
        {
            revision = this.custom_version;
            if (revision && this.changelog_url)
            {
                revision_elem = createLink({
                    tooltip: 'Open changelog',
                    text: encodeStringForHtml(revision),
                    href: this.changelog_url.replace('{version}', revision)
                });
            } else
            {
                revision_elem = document.createElement("span");
                if (revision)
                {
                    revision_elem.innerHTML =
                        `<span>${encodeStringForHtml(revision)}</span>`;
                } else
                {
                    revision_elem.innerHTML = '';
                }
            }
        }
        container.appendChild(revision_elem);
        if (revision)
        {
            const copy_link = createLink({
                tooltip: 'Copy revision to clipboard',
                text: '<i class="fas fa-copy"></i>',
                onclick: () =>
                {
                    copyToClipboard(revision);
                }
            });
            container.appendChild(copy_link);
        }

        return container;
    }

    isLogsDisabled()
    {
        return true;
    }

    renderLogs()
    {
        if (!this.log_names || !this.log_names.length)
            return '';

        const disabled = this.isLogsDisabled();

        const container = document.createElement("div");
        container.classList.add('link-container');

        for (const i in this.log_names)
        {
            const log_name = this.log_names[i];
            container.appendChild(createLink({
                disabled,
                tooltip: log_name,
                text: '<i class="fas fa-file-alt"></i>',
                onclick: () =>
                {
                    new InstanceLogWindow(this.app, Number(i), log_name,
                        this.id, this.name).open();
                }
            }));
        }

        return container;
    }

    renderRow()
    {
        const tr = document.createElement('tr');
        tr.id = this.row_id;

        for (const columnKey of this.columns.keys())
        {
            const _html = this.renderCell(columnKey);
            tr.appendChild(createTd(_html));
        }

        return tr;
    }

    renderCell(columnKey)
    {
    }

    updateRow(data)
    {
        const row = document.getElementById(this.row_id);
        if (!row)
            return;

        this.updateData(data);
        row.replaceWith(this.renderRow());
    }
}

class PodRow extends BaseRow
{
    constructor(app, data)
    {
        super(app, data);

        this.repo_url = app.repo_url;
        this.row_id = `pod-${this.name}`;
        this.is_repo = true;
    }

    updateData(data)
    {
        this.name = data.name;
        this.os = data.os;
        this.log_names = data.log_names;
        this.host = data.host;

        this._status = data.status;
        this.revision = data.revision;
        this.can_update = data.can_update;
    }

    get canUpdate()
    {
        return this.can_update && super.canUpdate;
    }

    isLogsDisabled()
    {
        return !this._hasUpdatableStatus();
    }

    _hasUpdatableStatus()
    {
        return this.status !== ServiceStatus.UPDATING
            && this.status !== ServiceStatus.DEAD;
    }

    _renderHost()
    {
        if (!this.host)
            return '';
        return `<span class="text-monospace">${this.host}</span>`;
    }

    _renderRevision()
    {
        return this.renderRevision();
    }

    _renderActions()
    {
        if (!this.revision)
            return '';
        return createLink({
            disabled: !this.canUpdate,
            tooltip: this.can_update
                ? 'Update pod'
                : 'Pod update needs start, stop and repo in the pod config',
            text: '<i class="fas fa-cloud-upload-alt"></i>',
            onclick: () =>
            {
                new InstanceUpdateWindow(highlightedText(this.name),
                    this.git_branch, false,
                    ({ revision }) =>
                {
                    this.app.podUpdate(this.name, revision).then((ok) =>
                    {
                        if (ok)
                            new ActionLogWindow(this.name, this.app).open();
                    })
                }).open();
            }
        });
    }

    renderCell(columnKey)
    {
        switch (columnKey)
        {
            case 'name':
                return this.getPodLink(this.name, this.host, this.os);
            case 'host':
                return this._renderHost();
            case 'revision':
                return this._renderRevision();
            case 'status':
                return this.renderStatus();
            case 'actions':
                return this._renderActions();
            case 'logs':
                return this.renderLogs();
            default:
                return this.data[columnKey] || "";
        }
    }
}

class InstanceRow extends BaseRow
{
    constructor(app, instance_data, pod_data)
    {
        super(app, instance_data);
        this.pod_data = pod_data;
        this.pod_status = this.pod_data !== undefined
                          ? this.pod_data.status : ServiceStatus.DEAD;
        this.row_id = `instance-${this.id}`;
    }

    updateData(data)
    {
        this.id = data.id;
        this.service_name = data.service_name;
        this.description = data.description;
        this.repo_url = data.repo_url;
        this.changelog_url = data.changelog_url;
        this.instance_name = data.instance_name;
        this.pod_name = data.pod_name;
        this.pod_host = data.pod_host;
        this.ports = data.ports;
        this.url = data.url;
        this.has_start_cmd = data.has_start_cmd;
        this.has_stop_cmd = data.has_stop_cmd;
        this.has_restart_cmd =
            !data.update_only && this.has_start_cmd && this.has_stop_cmd;
        this.is_repo = data.is_repo;
        this.log_names = data.log_names;
        this._status = data.status;
        this.revision = data.revision;
    }

    isLogsDisabled()
    {
        return this.status === ServiceStatus.UNKNOWN;
    }

    _hasUpdatableStatus()
    {
        return this.status !== ServiceStatus.UPDATING
            && this.status !== ServiceStatus.UNKNOWN;
    }

    get status()
    {
        return this.pod_status === ServiceStatus.DEAD
               ? ServiceStatus.UNKNOWN : this._status;
    }

    _renderPodShort()
    {
        const container = document.createElement("div");
        container.classList.add('link-container-no-gap');

        const pod_status = document.createElement("span");
        pod_status.innerHTML = StyledServiceStatus[this.pod_status];
        container.appendChild(pod_status);

        const pod_icon = createLink({
            tooltip: this.getTooltipForPod(this.pod_name, this.pod_host),
            text: PlatformIcons[this.pod_data.os],
            href: `/pod/${this.pod_name}`,
            target: '_self'
        });
        container.appendChild(pod_icon);

        return container;
    }

    _renderServiceName()
    {
        return createHrefStr(
            `/service/${this.service_name}`, this.service_name);
    }

    _renderInstanceName()
    {
        if (this.url)
            return createHrefStr(this.url, this.instance_name, null, true);
        return encodeStringForHtml(this.instance_name);
    }

    _renderActions()
    {
        const container = document.createElement("div");
        container.classList.add('link-container');

        if (this.revision && this.revision.has_update)
        {
            const link = createLink({
                disabled: !this.canUpdate,
                tooltip: 'Update instance',
                text: '<i class="fas fa-cloud-upload-alt"></i>',
                onclick: () =>
                {
                    new InstanceUpdateWindow(
                        highlightedText(this.id),
                        this.is_repo ? this.git_branch : this.custom_version,
                        this.has_restart_cmd, ({ revision, restart }) =>
                        {
                            this.app.instanceAction(
                                    this.id, 'update', { revision, restart })
                                .then((ok) =>
                                {
                                    if (ok)
                                        new ActionLogWindow(
                                            this.id, this.app).open();
                                });
                        }).open();
                }
            });
            container.appendChild(link);
        }
        if (this.has_start_cmd)
        {
            const link = createLink({
                disabled: this.app.readonly
                    || this.status !== ServiceStatus.DEAD
                    || this.status === ServiceStatus.UPDATING
                    || this.status === ServiceStatus.UNKNOWN,
                tooltip: 'Start instance',
                text: '<i class="fas fa-play"></i>',
                onclick: () =>
                {
                    // noinspection JSIgnoredPromiseFromCall
                    this.app.instanceAction(this.id, 'start');
                }
            });
            container.appendChild(link);
        }
        if (this.has_stop_cmd)
        {
            const link = createLink({
                disabled: this.app.readonly
                    || this.status !== ServiceStatus.ALIVE
                    || this.status === ServiceStatus.UPDATING
                    || this.status === ServiceStatus.UNKNOWN,
                tooltip: 'Stop instance',
                text: '<i class="fas fa-stop"></i>',
                onclick: () =>
                {
                    // noinspection JSIgnoredPromiseFromCall
                    this.app.instanceAction(this.id, 'stop');
                }
            });
            container.appendChild(link);
        }

        return container;
    }

    _renderPorts()
    {
        if (!this.ports || this.ports.length === 0)
            return '';
        return this.ports.map(
            port => `<span class="text-monospace">${port}</span>`).join(', ');
    }

    renderCell(columnKey)
    {
        switch (columnKey)
        {
            case 'pod_name':
                return this.getPodLink(
                    this.pod_name, this.pod_host,
                    this.pod_data.os, this.pod_status);
            case 'pod_short':
                return this._renderPodShort();
            case 'service_name':
                return this._renderServiceName();
            case 'instance_name':
                return this._renderInstanceName();
            case 'ports':
                return this._renderPorts();
            case 'revision':
                return this.renderRevision();
            case 'status':
                return this.renderStatus();
            case 'actions':
                return this._renderActions();
            case 'logs':
                return this.renderLogs();
            default:
                return this.data[columnKey] || "";
        }
    }

    updatePodStatus(status)
    {
        if (this.pod_name === status)
            return;
        const row = document.getElementById(this.row_id);
        if (!row)
            return;
        this.pod_status = status;
        row.replaceWith(this.renderRow());
    }
}
