class SocketSignals
{
    constructor()
    {
        this.connected = new signals.Signal();
        this.disconnected = new signals.Signal();
        this.pod_updated = new signals.Signal();
        this.instance_updated = new signals.Signal();

        this.socket = getAppSocket();
        this.socket.debug = false;

        this.initSocketListeners();
    }

    initSocketListeners()
    {
        this.socket.on('connect', () =>
        {
            console.log(`${Const.SOCKET_NAMESPACE} connected`);
            this.connected.dispatch();
        });

        this.socket.on('disconnect', () =>
        {
            console.log(`${Const.SOCKET_NAMESPACE} disconnected`);
            this.disconnected.dispatch();
        });

        this.socket.on('pod_updated', (pod_data) =>
        {
            console.log(`updated pod "${pod_data.name}" state`);
            this.pod_updated.dispatch(pod_data);
        });

        this.socket.on('instance_updated', (instance_data) =>
        {
            console.log(`updated instance "${instance_data.id}" state`);
            this.instance_updated.dispatch(instance_data);
        });
    }

    emit(command, ...args)
    {
        return new Promise((resolve, reject) =>
        {
            console.log(`emiting "${command}" command`);
            this.socket.emit(command, ...args, (response) =>
            {
                const isObject = response instanceof Object
                    && !(response instanceof Array);
                if (isObject && !response.success)
                {
                    console.error(response.error);
                    reject(response.error);
                } else
                {
                    if (!isObject)
                        response = { data: response };
                    resolve(response.data);
                }
            });
        });
    }

    async emitAndHandleError(command, ...args)
    {
        return await this.emit(command, ...args).then((data =>
        {
            return { success: true, data };
        }), error =>
        {
            new ModalError(error).open();
            return { success: false, error };
        });
    }
}
