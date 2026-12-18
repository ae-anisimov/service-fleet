const ServiceStatus = Object.freeze({
    ALIVE: 'alive',
    DEAD: 'dead',
    IDLE: 'idle',
    UPDATING: 'updating',
    UNKNOWN: 'unknown'
});

const StyledServiceStatus = Object.freeze({
    [ServiceStatus.ALIVE]: '<i class="fas fa-circle fa-fw" style="color:#00895A"></i>',
    [ServiceStatus.DEAD]: '<i class="fas fa-circle fa-fw" style="color:#D24317"></i>',
    [ServiceStatus.IDLE]: '<i class="fas fa-circle fa-fw" style="color:#00895A"></i>',
    [ServiceStatus.UPDATING]: '<span aria-busy="true"></span>',
    [ServiceStatus.UNKNOWN]: '<i class="fas fa-circle fa-fw" style="color:gray"></i>',
});

const PlatformIcons = Object.freeze({
    mac: '<i class="fab fa-apple fa-fw" style="color: #ABABAB"></i>',
    linux: '<i class="fab fa-linux fa-fw"></i>',
    win: '<i class="fab fa-windows fa-fw" style="color: #79C0FF"></i>'
});

const Const = Object.freeze({
    FETCHING_LOG_TIMEOUT_SEC: 1,
    SOCKET_NAMESPACE: '/app',
    BR_TAG_REGEX: /<br\s*\/?>/gi,
    HTML_TAGS_REGEX: /<[^>]+>/g,
});

const REPLACEMENTS_FOR_HTML = [
    [/&/g, '&amp;'],
    [/</g, '&lt;'],
    [/>/g, '&gt;'],
    [/'/g, '&apos;'],
    [/"/g, '&quot;'],
];
