class BaseDashboard
{
    TABLE_ID = 'table-id';
    TBODY_ID = 'tbody-id';

    constructor(readonly, columns)
    {
        this.readonly = readonly;
        this.columns = columns;
        this._createTable();

        this.title = document.getElementById('title-id');
        this.descr = document.getElementById('descr-id');
        this.table = document.getElementById(this.TBODY_ID);

        this.pods = new Map();
        this.instances = new Map();

        this.name = undefined;
        this.description = undefined;
        this.repo_url = undefined;

        this.socket_signals = new SocketSignals();
        this.socket_signals.connected.add(this.handleConnect, this);
        this.socket_signals.pod_updated.add(this.handleUpdatePod, this);
    }

    _createTable()
    {
        const container = document.getElementById(this.TABLE_ID);
        const table = document.createElement('table');
        table.classList.add('striped');
        const thead = document.createElement('thead');
        const tbody = document.createElement('tbody');
        tbody.id = this.TBODY_ID;

        const headerRow = document.createElement('tr');
        for (const colData of this.columns.values())
        {
            const th = document.createElement('th');
            th.textContent = colData.title;
            if (colData.width)
                th.style.width = colData.width;
            headerRow.appendChild(th);
        }
        thead.appendChild(headerRow);
        table.appendChild(thead);
        table.appendChild(tbody);

        container.innerHTML = '';
        container.appendChild(table);
    }

    handleConnect()
    {
    }

    handleUpdatePod()
    {
    }

    clear()
    {
        this.pods.clear();
        this.instances.clear();
        this.table.innerHTML = '';
    }

    updatePageTitle(title = undefined, updateBtn = true)
    {
        if (title === undefined)
            title = this.name;
        this.title.innerHTML = `${encodeStringForHtml(title)}`;

        if (this.description)
            this.descr.innerText = this.description;

        if (updateBtn)
        {
            this.title.appendChild(createLink({
                disabled: this.readonly,
                tooltip: 'Update all',
                text: '<small><i class="fas fa-cloud-upload-alt"></i></small>',
                onclick: () =>
                {
                    this.updateAll();
                }
            }));
        }
        if (this.repo_url)
        {
            this.title.appendChild(createLink({
                disabled: !this.repo_url,
                tooltip: 'Open GIT Origin',
                text: '<small><i class="fab fa-gitlab"></i></small>',
                href: this.repo_url
            }));
        }
    }

    updateAll()
    {

    }

    getLatestVersion(data, isRepo)
    {
        let result = '';
        if (isRepo)
        {
            let maxTs = -Infinity;
            for (const value of data.values())
            {
                const branch = value.revision?.branch;
                const curTs = value.revision?.ts;
                if (!branch || !curTs)
                    continue;

                if (curTs > maxTs)
                {
                    maxTs = curTs;
                    result = branch;
                }
            }
            result ||= 'develop';
        } else
        {
            const version = [...data.values()].sort((a, b) =>
            {
                const aVersion = a.revision?.version ?? '';
                const bVersion = b.revision?.version ?? '';
                if (aVersion > bVersion)
                    return -1;
                if (aVersion < bVersion)
                    return 1;
                return 0;
            });
            result = version[0]?.revision?.version ?? '';
        }
        return result;
    }
}

class PodsDashboard extends BaseDashboard
{
    constructor(readonly, repo_url)
    {
        super(readonly, new Map([
            ['name', { title: 'Name' }],
            ['host', { title: 'Host', width: '150px' }],
            ['revision', { title: 'Revision', width: '150px' }],
            ['status', { title: 'Status', width: '150px' }],
            ['actions', { title: 'Actions', width: '150px' }],
            ['logs', { title: 'Logs', width: '150px' }]
        ]));

        this.repo_url = repo_url;
        this.name = 'Pods';

        this.updatePageTitle();
    }

    async handleConnect()
    {
        this.clear();
        const response = await this.socket_signals.emitAndHandleError(
            'get_pod_states');
        if (!response.success) return;

        for (const [name, data] of Object.entries(response.data))
        {
            const row = new PodRow(this, data);
            this.pods.set(name, row);
            this.table.appendChild(row.renderRow());
        }
    }

    handleUpdatePod(pod_data)
    {
        const pod_name = pod_data.name;
        const pod = this.pods.get(pod_name);
        if (pod === undefined)
            return;

        pod.updateRow(pod_data);
        console.log(`update pod state: ${pod_name}`);
    }

    updateAll()
    {
        if (this.readonly)
            return;
        const version = this.getLatestVersion(this.pods, true);
        new InstanceUpdateWindow(
            'all pods', version, false, ({ revision }) =>
        {
            for (const [pod_name, pod] of this.pods)
            {
                if (pod.canUpdate)
                {
                    // noinspection JSIgnoredPromiseFromCall
                    this.podUpdate(pod_name, revision);
                    continue;
                }
                console.warn(`Can't update pod "${pod_name}", skipping...`);
            }
        }).open();
    }

    // Resolves to true when the pod accepted the update. On a refusal the
    // error window is already open.
    async podUpdate(pod_name, revision)
    {
        if (this.readonly)
            return false;
        const response = await this.socket_signals.emitAndHandleError(
            'run_update_pod', { pod_name, revision });
        return response.success;
    }
}

class ServiceDashboard extends BaseDashboard
{
    constructor(readonly, name, type)
    {
        let table_columns = new Map();
        if (type === 'service')
            table_columns.set('pod_name', { title: 'Pod' });
        else
            table_columns.set('service_name', { title: 'Service' });
        if (type === 'services')
            table_columns.set('pod_short', { title: 'Pod', width: '50px' });

        super(readonly, new Map([
            ...table_columns,
            ['instance_name', { title: 'Instance' }],
            ['ports', { title: 'Ports', width: '100px' }],
            ['revision', { title: 'Revision', width: '150px' }],
            ['status', { title: 'Status', width: '150px' }],
            ['actions', { title: 'Actions', width: '150px' }],
            ['logs', { title: 'Logs', width: '150px' }]
        ]));

        this.name = name;
        this.type = type;

        this.socket_signals.instance_updated.add(
            this._handleUpdateInstance, this);
    }

    _isService()
    {
        return this.type === 'service';
    }

    _isServices()
    {
        return this.type === 'services';
    }

    async handleConnect()
    {
        this.clear();

        const handlersMap = {
            'pod': 'get_instances_for_pod',
            'service': 'get_instances_for_service',
            'services': 'get_instances_for_services'
        };

        const response = await this.socket_signals.emitAndHandleError(
            handlersMap[this.type], this.name);
        if (!response.success) return;

        const data = response.data;

        const pod_states = data.pod_states;
        if (pod_states)
        {
            for (const [pod_name, pod_data] of
                Object.entries(pod_states))
            {
                this.pods.set(pod_name, pod_data);
            }
        }

        const instances_states = data.instances_states;
        if (instances_states)
        {
            instances_states.sort((a, b) =>
            {
                // Sort by service_name first
                if (a.service_name !== b.service_name)
                {
                    return a.service_name.localeCompare(b.service_name);
                }
                // then by instance_name within the same service
                return a.instance_name.localeCompare(b.instance_name);
            }).forEach((instance_data) =>
            {
                const pod_data = this.pods.get(instance_data.pod_name);
                const row = new InstanceRow(
                    this, instance_data, pod_data);
                this.instances.set(instance_data.id, row);
                this.table.appendChild(row.renderRow());
            });
        }

        this._updatePageTitle();
    }

    handleUpdatePod(pod_data)
    {
        const pod_name = pod_data.name;
        const pod = this.pods.get(pod_name);
        if (pod === undefined)
            return;
        this.pods.set(pod_name, pod_data);

        const pod_status = pod_data.status;
        if (pod_status === ServiceStatus.DEAD)
        {
            this._refreshServices();
            this._updatePageTitle();
        } else if (pod_status === ServiceStatus.ALIVE)
        {
            this.handleConnect();
        }
    }

    _handleUpdateInstance(instance_data)
    {
        const instance_id = instance_data.id;
        const instance = this.instances.get(instance_id);
        if (instance !== undefined)
            instance.updateRow(instance_data);
    }

    _getPodStatus(pod_name)
    {
        const pod = this.pods.get(pod_name);
        return pod !== undefined ? pod.status : ServiceStatus.DEAD;
    }

    _updatePageTitle()
    {
        if (this._isService())
        {
            const instance = this.instances.values().next().value;
            if (this.description === instance.description &&
                this.repo_url === instance.repo_url)
            {
                return;
            }

            this.repo_url = instance.repo_url;
            this.description = instance.description;
            this.updatePageTitle();
            return;
        }

        if (this._isServices())
        {
            this.updatePageTitle('Services', false);
            return;
        }

        const pod = this.pods.get(this.name);
        this.title.innerHTML = `${PlatformIcons[pod.os]} ${encodeStringForHtml(
            this.name)}`;

        const pod_status = getStyledStatus(this._getPodStatus(this.name), '');
        let descr = '';
        if (pod.host)
            descr = `<code>Host: ${pod.host}</code> `;
        descr += `<code>Status: ${pod_status}</code>`;
        this.descr.innerHTML = descr;
    }

    _refreshServices()
    {
        this.instances.forEach((row) =>
        {
            row.updatePodStatus(this._getPodStatus(row.pod_name));
        });
    }

    // Resolves to true when the pod accepted the action. On a refusal the
    // error window is already open.
    async instanceAction(instance_id, command, args)
    {
        if (this.readonly)
            return false;
        const response = await this.socket_signals.emitAndHandleError(
            'run_instance_action', { instance_id, command, args });
        return response.success;
    }

    updateAll()
    {
        if (this.readonly)
            return;
        const instance = this.instances.values().next().value;
        const version = this.getLatestVersion(
            this.instances, instance.is_repo);
        const title = highlightedText(instance.service_name);
        new InstanceUpdateWindow(
            ` all instances of ${title}`,
            version,
            instance.has_restart_cmd, ({ revision, restart }) =>
            {
                for (const [instance_id, instance] of this.instances)
                {
                    if (instance.canUpdate)
                    {
                        // noinspection JSIgnoredPromiseFromCall
                        this.instanceAction(
                            instance_id, 'update', { revision, restart });
                        continue;
                    }
                    console.warn(
                        `Can't update instance "${instance_id}", skipping...`);
                }
            }).open();
    }
}
