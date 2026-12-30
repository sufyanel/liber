import { HomeMenu } from "@web_enterprise/webclient/home_menu/home_menu";
import { patch } from "@web/core/utils/patch";
import { setFromHomeScreen, typeInOpenPalette } from "@prisma_global_search/js/search_bar";

// Typing on the home screen is how people open an app: Global Search then also
// lists the apps and menus whose name starts with what was typed.
patch(HomeMenu.prototype, {
    _onInputSearch() {
        const input = this.inputRef();
        // Fast typing: the window is already opening with the first letters.
        if (input && !this.compositionStart && typeInOpenPalette(input.value)) {
            input.value = "";
            return;
        }
        setFromHomeScreen(true);
        return super._onInputSearch();
    },
});
