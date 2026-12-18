// One Socket.IO connection to the /app namespace per page, shared by the
// dashboard and the error badge in the header.
function getAppSocket()
{
    if (!window.appSocket)
    {
        window.appSocket = io(
            `${location.origin}${Const.SOCKET_NAMESPACE}`, { timeout: 4000 });
    }
    return window.appSocket;
}

// Live unread-errors counter next to the bell (operators and admins only:
// the badge element is rendered only for them).
function initErrorBadge()
{
    if (!document.getElementById('error_badge'))
        return;
    const socket = getAppSocket();

    // Pushed by the server to operators and admins on every change.
    socket.on('error_events_updated', (data) => updateErrorBadge(data.unread));

    // Events are not replayed after a reconnect: re-read the counter.
    const sync = () => socket.emit('get_unread_errors', (response) =>
    {
        if (response && response.success)
            updateErrorBadge(response.data);
    });
    socket.on('connect', sync);
    if (socket.connected)
        sync();
}
