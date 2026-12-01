contract Uninitialized{

    struct St{
        uint a;
    }

    function func() {
        St st; // non init, but never read so its fine
        St memory st2;
        St st_bug;
        st_bug.a += 1;
    }    

    St stored;

    // Initialized before its use
    function good() {
        St storage st;
        st = stored;
        st.a += 1;
    }

    // Initialized on one branch only
    function bad2(bool c) {
        St storage st_branch;
        if (c) {
            st_branch = stored;
        }
        st_branch.a += 1;
    }

}
